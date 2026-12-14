# FlowCast IPTV · Backend

API de FlowCast, una plataforma de IPTV estilo Netflix. Un solo backend da servicio a todas las apps:

- **App de TV** para Samsung (Tizen) y LG (webOS)
- **App Android** (Kotlin + Jetpack Compose)
- **Panel de administración** web, en `/admin`

El catálogo (canales en vivo, películas y series) se lee del proveedor Xtream Codes de cada cuenta. FlowCast guarda lo que es del usuario: cuentas, perfiles, Mi Lista, Seguir viendo, preferencias y control parental.

## Capturas

![Inicio de la app de TV con el destacado de «Señal desde Calisto» y la fila «Seguir viendo películas» con el avance de cada título](docs/capturas/tv-inicio.jpg)

| | | |
|:---:|:---:|:---:|
| ![Pantalla «¿Quién está viendo?» con cinco perfiles, uno de ellos infantil](docs/capturas/tv-perfiles.jpg) | ![Inicio con la fila Mi Lista y el destacado de «Medianoche en el Hotel Aurora»](docs/capturas/tv-mi-lista.jpg) | ![Ficha de la película «Señal desde Calisto» con los botones Continuar, Idioma y Mi Lista](docs/capturas/tv-pelicula.jpg) |
| Perfiles | Inicio con Mi Lista | Ficha de película |
| ![Ficha de la serie «Puerto Ámbar» con sinopsis, reparto y temporadas](docs/capturas/tv-serie.jpg) | ![Episodios de la segunda temporada de «Puerto Ámbar» con imagen, sinopsis y duración](docs/capturas/tv-episodios.jpg) | ![TV en vivo con la vista previa del canal, lo que se emite ahora y después, y la guía de programación](docs/capturas/tv-en-vivo.jpg) |
| Ficha de serie | Temporadas y episodios | TV en vivo con guía |
| ![Búsqueda con el teclado en pantalla y los resultados de películas](docs/capturas/tv-busqueda.jpg) | ![Categoría bloqueada que pide el PIN parental para verse](docs/capturas/tv-control-parental.jpg) | ![Panel de administración con la lista de cuentas FlowCast y su proveedor](docs/capturas/admin-usuarios.jpg) |
| Búsqueda | Control parental | Administración: cuentas |
| ![Diálogo de una cuenta con los dispositivos que tienen la sesión abierta](docs/capturas/admin-usuario.jpg) | ![Pestaña Actividad con la versión de la app en cada dispositivo](docs/capturas/admin-actividad.jpg) | ![Pestaña Reproducción con gráficas por hora y por día, fallas y dispositivos](docs/capturas/admin-reproduccion.jpg) |
| Administración: sesiones | Administración: actividad | Administración: reproducción |

<sub>Las capturas salen de un entorno de demostración con un proveedor simulado: títulos, carteles, canales, guía, personas y cuentas son inventados.</sub>

## Funciones

- **Cuentas y sesiones:** registro, inicio de sesión con tokens de acceso y de refresco, sesiones por dispositivo y límite de intentos fallidos
- **Seguridad:** contraseñas con Argon2, credenciales del proveedor cifradas, CORS restringido, cabeceras de seguridad y documentación de la API oculta en producción
- **Perfiles:** avatares, perfiles infantiles, preferencias, y audio y subtítulos recordados por serie
- **Catálogo:**
  - canales en vivo con guía de programación (EPG)
  - películas y series agrupadas por idioma, con categorías traducidas
  - búsqueda y ordenamientos
- **Biblioteca:** Mi Lista, Seguir viendo y el historial, sincronizados entre dispositivos
- **Plataformas:** contenido organizado por plataforma de streaming, sincronizado cada día
- **Control parental:** PIN y bloqueo de categorías para adultos
- **Música:** biblioteca de audio propia
- **Saltar intro y créditos:** tiempos por episodio consultados en [SkipDB](https://skipdb.tv), con respaldo en lo que aprende cada serie
- **Administración:**
  - cuentas FlowCast: crear, editar, desactivar y eliminar
  - cuentas de proveedor: varias cuentas, una predeterminada y traspaso de usuarios al eliminar
  - dispositivos con sesión abierta: IP, modelo y sistema

## Tecnología

| | |
|---|---|
| Lenguaje | Python 3.13 |
| API | FastAPI + Uvicorn |
| Base de datos | PostgreSQL 17 con SQLAlchemy (async) |
| Seguridad | Argon2, JWT y cifrado de las credenciales del proveedor |
| Dependencias | [uv](https://docs.astral.sh/uv/) |

## Estructura

```
app/
  routers/    rutas de la API
  services/   lógica: proveedor Xtream, caché, catálogo, plataformas
  models/     tablas de la base de datos
  schemas/    formatos de entrada y salida
  static/     panel de administración
db/           esquema de PostgreSQL
tools/        rutinas: sincronizar plataformas, crear administrador, migraciones
```

## Correr en local

```bash
uv sync
cp .env.example .env
uv run uvicorn app.main:aplicacion --reload
```

1. **Base de datos:** crea la base siguiendo [`db/README.md`](db/README.md).
2. **Configuración:** llena el `.env`.
3. **Administrador:** créalo con `uv run python -m tools.crear_administrador`.

La API queda en `http://localhost:8000` y el panel en `http://localhost:8000/admin`.

Con `DOCUMENTACION_PUBLICA=true` en el `.env`, la documentación interactiva queda disponible en `/docs`.

## Calidad de código

```bash
uv run ruff check app
uv run ruff format --check app
```

## Datos de terceros

- Tiempos de intro y créditos: [SkipDB](https://skipdb.tv) y sus colaboradores, bajo [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Se consultan en modo de solo lectura para mostrarlos durante la reproducción; no se copian a la base de datos de FlowCast.
- Información de títulos: [TMDB](https://www.themoviedb.org). FlowCast usa la API de TMDB, pero TMDB no lo respalda ni lo certifica.

## Autores

- Álvaro Gómez ([@Pegazusk](https://github.com/Pegazusk))
- Saúl Villeda
