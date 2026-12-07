import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx2 as httpx
from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.deps import SesionBD, UsuarioActual
from app.models import EquipoFavorito, Perfil
from app.routers.catalogo import (
    SEGUNDOS_LISTAS,
    ConexionPropia,
    Control,
    _categorias_bloqueadas,
    _consultar,
    _esta_bloqueado,
    _lista_completa,
)
from app.routers.conexiones import ClienteHTTP
from app.routers.perfiles import PerfilPropio
from app.schemas import catalogo as esquemas
from app.schemas.deportes import (
    Deporte,
    EquipoFavoritoRespuesta,
    EquipoLiga,
    EquipoPartido,
    LigaDeporte,
    Partido,
    RespuestaDeportes,
)
from app.services import cache, deportes, guia, sportsdb, xtream

router = APIRouter(tags=["deportes"])

SEGUNDOS_CRUCE = 300
PARECIDO_MINIMO = 0.9


def _catalogo() -> list[Deporte]:
    resultado = []
    for clave, nombre in deportes.DEPORTES.items():
        ligas = [
            LigaDeporte(clave=liga.clave, nombre=liga.nombre)
            for liga in deportes.LIGAS
            if liga.deporte == clave and liga.tipo == "partido" and deportes.con_fuente(liga)
        ]
        if ligas:
            resultado.append(Deporte(clave=clave, nombre=nombre, ligas=ligas))
    return resultado


def _liga(clave: str) -> deportes.Liga:
    liga = deportes.LIGAS_POR_CLAVE.get(clave)
    if liga is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Liga no encontrada")
    return liga


async def _equipos(liga: deportes.Liga, cliente: httpx.AsyncClient) -> list[deportes.Equipo]:
    try:
        return await deportes.equipos_de_liga(liga, cliente, urgente=True)
    except sportsdb.FuenteNoDisponible as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, detail="No se pudo consultar la lista de equipos"
        ) from error


async def _perfil_del_usuario(
    sesion_bd: SesionBD, usuario: UsuarioActual, perfil_id: uuid.UUID | None
) -> Perfil | None:
    if perfil_id is None:
        return None
    perfil = await sesion_bd.get(Perfil, perfil_id)
    return perfil if perfil is not None and perfil.usuario_id == usuario.id else None


async def _favoritos(sesion_bd: SesionBD, perfil: Perfil | None) -> list[EquipoFavorito]:
    if perfil is None:
        return []
    consulta = (
        select(EquipoFavorito)
        .where(EquipoFavorito.perfil_id == perfil.id)
        .order_by(EquipoFavorito.creado_en)
    )
    return list((await sesion_bd.execute(consulta)).scalars())


def _es_de_la_fuente_anterior(favorito: EquipoFavorito) -> bool:
    if not favorito.logo or "espn" in favorito.logo:
        return True
    return not deportes.es_propio(favorito.liga, favorito.equipo_id)


async def _poner_al_dia(
    sesion_bd: SesionBD,
    favoritos: list[EquipoFavorito],
    equipos: dict[str, list[deportes.Equipo]],
) -> list[EquipoFavorito]:
    resultado = []
    cambio = False
    for favorito in favoritos:
        candidatos = [e for e in equipos.get(favorito.liga, []) if e.id]
        vigente = any(e.id == favorito.equipo_id for e in candidatos)
        if not candidatos or vigente or not _es_de_la_fuente_anterior(favorito):
            resultado.append(favorito)
            continue
        nuevo = max(candidatos, key=lambda e: deportes.parecido(favorito.nombre, e))
        if deportes.parecido(favorito.nombre, nuevo) < PARECIDO_MINIMO:
            resultado.append(favorito)
            continue
        cambio = True
        actual = await sesion_bd.get(EquipoFavorito, (favorito.perfil_id, favorito.liga, nuevo.id))
        if actual is None:
            actual = EquipoFavorito(
                perfil_id=favorito.perfil_id,
                liga=favorito.liga,
                equipo_id=nuevo.id,
                deporte=favorito.deporte,
                nombre=nuevo.nombre,
                logo=nuevo.logo,
                creado_en=favorito.creado_en,
            )
            sesion_bd.add(actual)
        await sesion_bd.delete(favorito)
        resultado.append(actual)
    if cambio:
        await sesion_bd.commit()
    return resultado


def _equipos_de(partidos: list[deportes.Partido]) -> dict[str, list[deportes.Equipo]]:
    equipos: dict[str, list[deportes.Equipo]] = {}
    for partido in partidos:
        if partido.liga_clave and partido.local is not None and partido.visitante is not None:
            equipos.setdefault(partido.liga_clave, []).extend([partido.local, partido.visitante])
    return equipos


def _respuesta_favorito(favorito: EquipoFavorito) -> EquipoFavoritoRespuesta:
    liga = deportes.LIGAS_POR_CLAVE.get(favorito.liga)
    return EquipoFavoritoRespuesta(
        liga=favorito.liga,
        liga_nombre=liga.nombre if liga else favorito.liga,
        deporte=favorito.deporte,
        equipo_id=favorito.equipo_id,
        nombre=favorito.nombre,
        logo=favorito.logo,
    )


@router.get("/deportes", response_model=list[Deporte])
async def listar_deportes(_usuario: UsuarioActual) -> list[Deporte]:
    return _catalogo()


@router.get("/deportes/ligas/{liga}/equipos", response_model=list[EquipoLiga])
async def equipos_de_liga(
    liga: str,
    usuario: UsuarioActual,
    sesion_bd: SesionBD,
    cliente: ClienteHTTP,
    perfil_id: uuid.UUID | None = None,
) -> list[EquipoLiga]:
    datos = _liga(liga)
    equipos = await _equipos(datos, cliente)
    perfil = await _perfil_del_usuario(sesion_bd, usuario, perfil_id)
    favoritos = await _poner_al_dia(sesion_bd, await _favoritos(sesion_bd, perfil), {liga: equipos})
    marcados = {f.equipo_id for f in favoritos if f.liga == liga}
    return [
        EquipoLiga(id=e.id, nombre=e.nombre, logo=e.logo, favorito=e.id in marcados)
        for e in equipos
    ]


@router.get("/perfiles/{perfil_id}/equipos", response_model=list[EquipoFavoritoRespuesta])
async def mis_equipos(perfil: PerfilPropio, sesion_bd: SesionBD) -> list[EquipoFavoritoRespuesta]:
    return [_respuesta_favorito(f) for f in await _favoritos(sesion_bd, perfil)]


@router.put(
    "/perfiles/{perfil_id}/equipos/{liga}/{equipo_id}",
    response_model=EquipoFavoritoRespuesta,
)
async def agregar_equipo(
    liga: str,
    equipo_id: str,
    perfil: PerfilPropio,
    sesion_bd: SesionBD,
    cliente: ClienteHTTP,
) -> EquipoFavoritoRespuesta:
    datos = _liga(liga)
    equipo = next((e for e in await _equipos(datos, cliente) if e.id == equipo_id), None)
    if equipo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Equipo no encontrado")
    favorito = await sesion_bd.get(EquipoFavorito, (perfil.id, liga, equipo_id))
    if favorito is None:
        favorito = EquipoFavorito(perfil_id=perfil.id, liga=liga, equipo_id=equipo_id)
        sesion_bd.add(favorito)
    favorito.deporte = datos.deporte
    favorito.nombre = equipo.nombre
    favorito.logo = equipo.logo
    await sesion_bd.commit()
    return _respuesta_favorito(favorito)


@router.delete(
    "/perfiles/{perfil_id}/equipos/{liga}/{equipo_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def quitar_equipo(
    liga: str, equipo_id: str, perfil: PerfilPropio, sesion_bd: SesionBD
) -> None:
    favorito = await sesion_bd.get(EquipoFavorito, (perfil.id, liga, equipo_id))
    if favorito is not None:
        await sesion_bd.delete(favorito)
        await sesion_bd.commit()


@router.get("/conexiones/{conexion_id}/deportes", response_model=RespuestaDeportes)
async def partidos_de_hoy(
    contexto: ConexionPropia,
    usuario: UsuarioActual,
    control: Control,
    sesion_bd: SesionBD,
    cliente: ClienteHTTP,
    perfil_id: Annotated[uuid.UUID | None, Query()] = None,
    eventos: Annotated[bool, Query(description="Incluir F1, UFC, golf, box y lucha")] = False,
) -> RespuestaDeportes:
    ahora = datetime.now(UTC)
    eventos_hoy = await deportes.eventos_de_hoy(cliente, ahora)
    resto = deportes.resto_de_hoy(ahora)

    async def calcular() -> list[deportes.Partido]:
        canales, categorias = await _datos_de_partidos(contexto, cliente)
        nombres = {c.id: c.nombre for c in categorias}
        hoy = ahora.astimezone(deportes.ZONA).date()
        deportivos = deportes.canales_deportivos(canales, nombres, hoy)
        armados = deportes.armar_partidos(
            eventos_hoy,
            deportes.canales_con_partido(canales, nombres, hoy),
            deportivos,
            resto=resto,
        )
        deportes.completar_logos(armados, deportes.indice_de_logos())
        completa = await _guia_o_nada(contexto, cliente)
        if completa is not None:
            deportes.cruzar_con_guia(armados, completa, deportivos)
            armados.extend(deportes.eventos_de_guia(completa, deportivos, ahora, armados))
        return armados

    al_dia = eventos_hoy + resto
    cruzados = await cache.obtener_o_calcular(
        contexto.clave("deportes", deportes.huella(al_dia)), calcular, SEGUNDOS_CRUCE
    )
    partidos = deportes.sueltos_al_momento(deportes.con_marcadores(cruzados, al_dia), ahora)
    bloqueadas = await _categorias_bloqueadas(contexto, cliente, control.bloqueos, "en_vivo")
    perfil = await _perfil_del_usuario(sesion_bd, usuario, perfil_id)
    guardados = await _poner_al_dia(
        sesion_bd, await _favoritos(sesion_bd, perfil), _equipos_de(partidos)
    )
    favoritos = {(f.liga, f.equipo_id) for f in guardados}
    visibles = deportes.para_perfil(
        partidos,
        favoritos,
        lambda canal: control.desbloqueado or not _esta_bloqueado(canal, bloqueadas),
    )
    deportes.seguir(visibles)
    if not eventos:
        visibles = [p for p in visibles if p.tipo == "partido"]
    return RespuestaDeportes(
        actualizado_en=ahora,
        deportes=_catalogo(),
        mis_equipos=len(favoritos),
        partidos=[_partido(p) for p in visibles],
    )


async def _guia_o_nada(contexto, cliente) -> guia.Guia | None:
    try:
        return await guia.obtener(contexto.credenciales, cliente)
    except (xtream.ErrorXtream, httpx.HTTPError, ValueError):
        return None


async def _datos_de_partidos(contexto, cliente):
    canales = await _lista_completa(contexto, cliente, "en_vivo")
    categorias = await _consultar(
        contexto.clave("categorias", "en_vivo"),
        SEGUNDOS_LISTAS,
        lambda: xtream.obtener_categorias(contexto.credenciales, "en_vivo", cliente=cliente),
    )
    return canales, categorias


def _equipo(equipo: deportes.Equipo | None) -> EquipoPartido | None:
    if equipo is None:
        return None
    return EquipoPartido(nombre=equipo.nombre, logo=equipo.logo, marcador=equipo.marcador)


def _partido(partido: deportes.Partido) -> Partido:
    return Partido(
        id=partido.id,
        deporte=partido.deporte,
        liga=partido.liga,
        liga_clave=partido.liga_clave,
        estado=partido.estado,
        detalle=partido.detalle,
        inicio=None if partido.estado == "sin_datos" else partido.inicio,
        fin=partido.fin,
        tipo=partido.tipo,
        nombre=partido.nombre,
        logo=partido.logo,
        competidores=list(partido.competidores),
        local=_equipo(partido.local),
        visitante=_equipo(partido.visitante),
        favorito=partido.favorito,
        canales=[esquemas.Canal.model_validate(c) for c in partido.canales],
    )
