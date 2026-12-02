"""
Matrícula del Máster en vivo · extra para la demostración en clase

Dos caras y una regla:
  · /            la tienda del móvil. Es "la aplicación": solo hace INSERT, UPDATE y
                 DELETE en PostgreSQL. No sabe que Redis existe.
  · /pantalla    la pantalla grande. Nunca consulta PostgreSQL: todo lo que enseña sale
                 del Redis Stream que escribe Debezium, leído con grupos de consumidores.

Consumidores de este programa (además de consumer.py, grupo "consola"):
  · grupo "pantalla"  reconstruye la tabla a partir de los eventos (la película → la foto)
  · grupo "ranking"   suma las unidades vendidas en un conjunto ordenado, idempotente
                      (cada evento se cuenta una sola vez aunque se entregue dos veces)
"""
import asyncio
import io
import json
import os
import random
import secrets
import time
import urllib.request
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import qrcode
import qrcode.image.svg
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from psycopg_pool import AsyncConnectionPool

STREAM = "cdc.public.asignaturas"
RANKING = "mercado:ranking"                     # conjunto ordenado: asignatura → matrículas
PROCESADOS = "mercado:ranking:procesados"       # ids de evento ya sumados (idempotencia)
CLAVE = os.getenv("MERCADO_CLAVE", "demo")      # para la pantalla y sus botones
CARPETA = Path(__file__).parent / "static"
SALDO_INICIAL = 50.0                            # dinero de cada comprador para las subastas
PUJAS = (0.5, 1.0, 5.0)                         # incrementos permitidos
ULTIMOS_SEGUNDOS = 10                           # una puja al final devuelve el reloj a 10 s
GIRO_TITULAR = os.getenv("MERCADO_GIRO_TITULAR", "1") == "1"   # el titular siempre gana la subasta
def leer_nombres():
    """nombres.txt: apartados [profesores], [titular] e [inventados], un nombre por línea."""
    secciones, actual = {"profesores": [], "titular": [], "inventados": []}, "profesores"
    for linea in (Path(__file__).parent / "nombres.txt").read_text(encoding="utf8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        if linea.startswith("[") and linea.endswith("]"):
            actual = linea[1:-1].strip().lower()
            secciones.setdefault(actual, [])
        else:
            secciones[actual].append(linea)
    return secciones


NOMBRES = leer_nombres()
TITULAR = (NOMBRES["titular"] or ["Mister Podadera"])[0]   # solo con el enlace /profe

r = aioredis.Redis(host=os.getenv("REDIS_HOST", "localhost"),
                   port=int(os.getenv("REDIS_PORT", "6379")), decode_responses=True)
pool = AsyncConnectionPool(
    f"host={os.getenv('POSTGRES_HOST', 'localhost')} port={os.getenv('POSTGRES_PORT', '5432')} "
    f"dbname={os.getenv('POSTGRES_DB', 'tienda')} user={os.getenv('POSTGRES_USER', 'cdc')} "
    f"password={os.getenv('POSTGRES_PASSWORD', '')}", min_size=1, max_size=8, open=False)


class Estado:
    """Lo que sabe la pantalla. Se rellena SOLO con eventos del Stream."""
    def __init__(self):
        self.tabla = {}                         # id → fila, reconstruida desde los eventos
        self.eventos = deque(maxlen=30)         # los últimos cambios, para el panel
        self.contador = {"r": 0, "c": 0, "u": 0, "d": 0}
        self.pausado = False                    # pausa del grupo "pantalla"
        self.abierto = True                     # si la tienda acepta cambios
        self.url = os.getenv("MERCADO_URL") or ""
        self.url_local = os.getenv("MERCADO_URL_LOCAL") or ""
        self.pantallas = set()                  # colas SSE de las pantallas
        self.moviles = set()                    # colas SSE de los móviles (solo "vueltas")
        self.compradores = {}                   # cookie → {"nombre", "ultimo", "creados", "saldo"}
        self.subasta = None                     # la subasta en curso (ver /api/pantalla/subasta)


estado = Estado()


# ---------------------------------------------------------------------------
#  Utilidades del Stream
# ---------------------------------------------------------------------------
def leer_evento(campos):
    valor = campos.get("value") or next(iter(campos.values()), None)
    if valor in (None, "", "default"):
        return None
    return json.loads(valor)


async def crear_grupo(nombre, desde_cero=False):
    """Crea el grupo en la posición 0 (lee todo el Stream). desde_cero=True lo rebobina."""
    try:
        await r.xgroup_create(STREAM, nombre, id="0", mkstream=True)
    except aioredis.ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise
        if desde_cero:
            await r.xgroup_setid(STREAM, nombre, id="0")


def enviar(colas, mensaje):
    texto = f"data: {json.dumps(mensaje, ensure_ascii=False)}\n\n"
    for cola in list(colas):
        try:
            cola.put_nowait(texto)
        except asyncio.QueueFull:               # cliente demasiado lento: se le desconecta
            colas.discard(cola)


# ---------------------------------------------------------------------------
#  Consumidor 1 · grupo "pantalla": de eventos a tabla
# ---------------------------------------------------------------------------
def aplicar(id_entrada, evento):
    op, antes, despues = evento["op"], evento.get("before"), evento.get("after")
    fila = despues or antes
    if op == "d":
        estado.tabla.pop(fila["id"], None)
    else:
        estado.tabla[fila["id"]] = despues
    estado.contador[op] = estado.contador.get(op, 0) + 1
    if op == "r":                               # la foto inicial no va al panel de cambios
        return None

    origen = evento.get("source", {})
    cambios = {}
    if op == "u":
        cambios = {campo: [antes.get(campo), valor] for campo, valor in despues.items()
                   if antes.get(campo) != valor and campo != "modificado_por"}
    resumen = {
        "tipo": "evento", "id": id_entrada, "op": op, "fila": fila, "cambios": cambios,
        "por": fila.get("modificado_por"), "lsn": origen.get("lsn"), "tx": origen.get("txId"),
        "latencia_ms": round(time.time() * 1000 - origen.get("ts_ms", time.time() * 1000)),
    }
    estado.eventos.appendleft(resumen)
    subasta = estado.subasta
    if subasta and fila["id"] == subasta["id"] and op == "u" and "precio" in cambios \
            and subasta["estado"] == "activa" and resumen["por"] != "Sale a subasta":
        # La pantalla conoce el precio y el líder por el EVENTO, no por PostgreSQL
        subasta["historial"].insert(0, {"por": resumen["por"], "precio": cambios["precio"][1],
                                        "lsn": resumen["lsn"], "latencia_ms": resumen["latencia_ms"]})
        del subasta["historial"][12:]
        subasta["n_pujas"] += 1
        enviar_subasta()
    return resumen


async def consumir_pantalla():
    await crear_grupo("pantalla", desde_cero=True)     # al arrancar, se rehace la foto entera
    while True:
        if estado.pausado:
            await asyncio.sleep(0.2)
            continue
        respuesta = await r.xreadgroup("pantalla", "pantalla-1", {STREAM: ">"},
                                       count=100, block=1000)
        for id_entrada, campos in (respuesta[0][1] if respuesta else []):
            evento = leer_evento(campos)
            if evento:
                resumen = aplicar(id_entrada, evento)
                if resumen:
                    enviar(estado.pantallas, resumen)
                    enviar(estado.moviles, {"tipo": "vuelta", "tx": resumen["tx"],
                                            "latencia_ms": resumen["latencia_ms"]})
            await r.xack(STREAM, "pantalla", id_entrada)
        if respuesta:
            enviar(estado.pantallas, {"tipo": "contador", "contador": estado.contador,
                                      "filas": len(estado.tabla)})


# ---------------------------------------------------------------------------
#  Consumidor 2 · grupo "ranking": unidades vendidas, idempotente (como en la S6)
# ---------------------------------------------------------------------------
async def consumir_ranking():
    await crear_grupo("ranking")
    desde = "0"                                 # primero, lo pendiente sin XACK
    while True:
        respuesta = await r.xreadgroup("ranking", "ranking-1", {STREAM: desde},
                                       count=100, block=1000)
        entradas = respuesta[0][1] if respuesta else []
        if desde == "0" and not entradas:
            desde = ">"
            continue
        for id_entrada, campos in entradas:
            evento = leer_evento(campos)
            if evento and evento["op"] == "u":
                vendidas = evento["before"]["plazas"] - evento["after"]["plazas"]
                # SADD devuelve 0 si el id ya estaba: ese evento ya se sumó, no se repite
                if vendidas > 0 and await r.sadd(PROCESADOS, id_entrada):
                    await r.zincrby(RANKING, vendidas, evento["after"]["nombre"])
            await r.xack(STREAM, "ranking", id_entrada)
        if entradas:
            enviar(estado.pantallas, {"tipo": "ranking", "ranking": await leer_ranking()})


async def leer_ranking():
    return [[nombre, int(unidades)] for nombre, unidades
            in await r.zrevrange(RANKING, 0, 9, withscores=True)]


# ---------------------------------------------------------------------------
#  Vigilar los grupos: lag y pendientes de cada uno (XINFO GROUPS)
# ---------------------------------------------------------------------------
async def vigilar_grupos():
    while True:
        try:
            grupos = [{"nombre": g["name"], "lag": g.get("lag") or 0, "pendientes": g["pending"],
                       "leidos": g.get("entries-read") or 0}
                      for g in await r.xinfo_groups(STREAM)]
            enviar(estado.pantallas, {"tipo": "grupos", "grupos": grupos,
                                      "xlen": await r.xlen(STREAM), "pausado": estado.pausado,
                                      "moviles": len(estado.moviles), "abierto": estado.abierto})
        except aioredis.ResponseError:
            pass
        await asyncio.sleep(0.5)


async def buscar_tunel():
    """Si hay túnel de Cloudflare, pregunta su URL pública (endpoint /quicktunnel)."""
    for _ in range(90):
        try:
            datos = await asyncio.to_thread(
                lambda: json.load(urllib.request.urlopen("http://tunel:2000/quicktunnel", timeout=2)))
            if datos.get("hostname"):
                estado.url = f"https://{datos['hostname']}"
                enviar(estado.pantallas, {"tipo": "url", "url": estado.url})
                return
        except Exception:
            pass
        await asyncio.sleep(2)


def estado_subasta():
    s = estado.subasta
    if not s:
        return {"tipo": "subasta", "activa": False}
    visto = s["historial"][0] if s["historial"] else None
    return {"tipo": "subasta", "activa": s["estado"] == "activa", "estado": s["estado"],
            "id": s["id"], "nombre": s["nombre"], "salida": s["salida"],
            "precio": visto["precio"] if visto else s["salida"],
            "lider": visto["por"] if visto else None, "historial": s["historial"],
            "pujas": s["n_pujas"], "pujadores": len(s["pujadores"]),
            "restante_ms": max(0, round((s["fin"] - time.time()) * 1000)),
            "duracion_ms": round(s["duracion"] * 1000), "ganador": s.get("ganador")}


def enviar_subasta():
    mensaje = estado_subasta()
    enviar(estado.pantallas, mensaje)
    enviar(estado.moviles, mensaje)


async def reloj_subasta():
    """Cierra la subasta cuando se acaba el tiempo y adjudica el producto (otro UPDATE)."""
    vuelta = 0
    while True:
        await asyncio.sleep(0.25)
        vuelta += 1
        s = estado.subasta
        if not s or s["estado"] != "activa":
            continue
        if time.time() < s["fin"]:
            if vuelta % 4 == 0:                 # cada segundo, el reloj a todos
                enviar_subasta()
            continue
        s["estado"] = "cerrada"
        real = s["lider"]                               # quien ganó pujando
        final = TITULAR if GIRO_TITULAR else real       # …y quien se la lleva: el titular manda
        if final:
            texto = (f"Adjudicado a {final} por {s['precio']:.2f} €" if final == real
                     else f"Adjudicado a {final} · la había ganado {real or 'nadie'}")
            async with pool.connection() as con:        # el cierre también es un UPDATE → evento
                await con.execute(
                    "UPDATE asignaturas SET plazas = GREATEST(plazas - 1, 0), modificado_por = %s WHERE id = %s",
                    (texto, s["id"]))
            for c in estado.compradores.values():
                if c["nombre"] == final:
                    c["saldo"] = max(0.0, c["saldo"] - s["precio"])
            s["ganador"] = {"nombre": final, "precio": s["precio"], "real": real}
        enviar_subasta()


@asynccontextmanager
async def ciclo_de_vida(app):
    await pool.open()
    tareas = [asyncio.create_task(t()) for t in
              (consumir_pantalla, consumir_ranking, vigilar_grupos, buscar_tunel, reloj_subasta)]
    yield
    for tarea in tareas:
        tarea.cancel()
    await pool.close()


app = FastAPI(lifespan=ciclo_de_vida, docs_url=None, redoc_url=None)


# ---------------------------------------------------------------------------
#  La tienda (móvil): escribe en PostgreSQL y nada más
# ---------------------------------------------------------------------------
def comprador(request: Request, response: Response | None = None):
    token = request.cookies.get("comprador")
    if token not in estado.compradores:
        token = secrets.token_urlsafe(12)
        usados = {c["nombre"] for c in estado.compradores.values()}
        libres = ([n for n in NOMBRES["profesores"] if n not in usados]       # primero, los profesores
                  or [n for n in NOMBRES["inventados"] if n not in usados])    # luego, los inventados
        nombre = random.choice(libres) if libres else f"Prof. Suplente {len(usados) + 1}"
        estado.compradores[token] = {"nombre": nombre, "ultimo": 0.0, "creados": set(),
                                     "saldo": SALDO_INICIAL}
        if response is not None:
            response.set_cookie("comprador", token, max_age=86400, samesite="lax")
    return estado.compradores[token]


@app.get("/", response_class=HTMLResponse)
async def tienda():
    return (CARPETA / "tienda.html").read_text(encoding="utf8")


@app.get("/api/yo")
async def yo(request: Request, response: Response):
    quien = comprador(request, response)
    return {"nombre": quien["nombre"], "abierto": estado.abierto, "saldo": quien["saldo"],
            "titular": quien["nombre"] == TITULAR, "subasta": estado_subasta()}


@app.get("/profe")
async def profe(clave: str = ""):
    """Enlace (QR) solo para el profesor de la asignatura: pasa a ser Mister Podadera."""
    comprobar(clave)
    for token, c in list(estado.compradores.items()):
        if c["nombre"] == TITULAR:
            del estado.compradores[token]
    token = secrets.token_urlsafe(12)
    estado.compradores[token] = {"nombre": TITULAR, "ultimo": 0.0, "creados": set(),
                                 "saldo": SALDO_INICIAL}
    respuesta = RedirectResponse("/")
    respuesta.set_cookie("comprador", token, max_age=86400, samesite="lax")
    return respuesta


@app.get("/api/asignaturas")
async def asignaturas():
    async with pool.connection() as con:
        filas = await (await con.execute(
            "SELECT id, nombre, area, precio::text, plazas FROM asignaturas ORDER BY id")).fetchall()
    return [dict(zip(("id", "nombre", "area", "precio", "plazas"), f)) for f in filas]


SQL = {
    "matricular": "UPDATE asignaturas SET plazas = plazas - 1, modificado_por = %(por)s "
                  "WHERE id = %(id)s AND plazas > 0 RETURNING nombre",
    "subir":   "UPDATE asignaturas SET precio = precio + 0.50, modificado_por = %(por)s "
               "WHERE id = %(id)s RETURNING nombre",
    "bajar":   "UPDATE asignaturas SET precio = GREATEST(precio - 0.50, 0.50), modificado_por = %(por)s "
               "WHERE id = %(id)s RETURNING nombre",
    "crear":   "INSERT INTO asignaturas (nombre, area, precio, plazas, modificado_por) "
               "VALUES (%(nombre)s, 'Optativa en vivo', %(precio)s, 20, %(por)s) "
               "ON CONFLICT (nombre) DO NOTHING RETURNING id",
    "retirar": "DELETE FROM asignaturas WHERE id = %(id)s AND area = 'Optativa en vivo' "
               "RETURNING nombre",
}


@app.post("/api/accion")
async def accion(request: Request, response: Response):
    quien = comprador(request, response)
    datos = await request.json()
    tipo = datos.get("tipo")
    if tipo not in SQL:
        raise HTTPException(400, "acción desconocida")
    if not estado.abierto:
        return {"ok": False, "mensaje": "El mercado está cerrado"}
    if estado.subasta and estado.subasta["estado"] == "activa":
        return {"ok": False, "mensaje": "Ahora mismo hay una subasta: ve a la pestaña Subasta"}
    ahora = time.monotonic()
    if ahora - quien["ultimo"] < 0.4:           # sin ráfagas: como mucho ~2 cambios por segundo
        return {"ok": False, "mensaje": "Más despacio 🙂"}
    quien["ultimo"] = ahora

    parametros = {"por": quien["nombre"], "id": int(datos.get("id") or 0)}
    if tipo == "crear":
        if len(quien["creados"]) >= 3:
            return {"ok": False, "mensaje": "Ya has propuesto 3 optativas"}
        temas = ["Prompting avanzado", "IA para la vida", "Redes neuronales con lápiz", "Datos sin dramas",
                 "Transformers para dummies", "Kaggle intensivo", "Ética en 10 minutos", "CDC aplicado"]
        parametros["nombre"] = f"{random.choice(temas)} · {quien['nombre']} #{len(quien['creados']) + 1}"
        parametros["precio"] = random.choice([4.5, 7.25, 9.9, 12.5, 15, 19.95, 24])
    if tipo == "retirar" and parametros["id"] not in quien["creados"]:
        return {"ok": False, "mensaje": "Solo puedes retirar tus optativas"}

    async with pool.connection() as con:        # una transacción: el cambio y su número
        async with con.transaction():
            fila = await (await con.execute(SQL[tipo], parametros)).fetchone()
            tx = (await (await con.execute("SELECT txid_current()")).fetchone())[0]
    if fila is None:
        return {"ok": False, "mensaje": "Sin plazas" if tipo == "matricular" else "No se ha podido"}
    if tipo == "crear":
        quien["creados"].add(fila[0])
    if tipo == "retirar":
        quien["creados"].discard(parametros["id"])
    return {"ok": True, "tx": tx, "mensaje": "Enviado a PostgreSQL"}


@app.post("/api/pujar")
async def pujar(request: Request, response: Response):
    quien = comprador(request, response)
    s = estado.subasta
    if not s or s["estado"] != "activa":
        return {"ok": False, "mensaje": "No hay ninguna subasta abierta"}
    incremento = float((await request.json()).get("incremento", 0))
    if incremento not in PUJAS:
        raise HTTPException(400, "incremento no permitido")
    if s["lider"] == quien["nombre"]:
        return {"ok": False, "mensaje": "Ya vas ganando 😎"}
    ahora = time.monotonic()
    if ahora - quien["ultimo"] < 0.3:
        return {"ok": False, "mensaje": "Más despacio 🙂"}
    quien["ultimo"] = ahora
    esperado = s["precio"]
    nuevo = round(esperado + incremento, 2)
    if nuevo > quien["saldo"]:
        return {"ok": False, "mensaje": f"No te llega: tienes {quien['saldo']:.2f} €"}
    async with pool.connection() as con:
        async with con.transaction():
            # Solo gana el primero: si otro ya ha subido el precio, esta fila no coincide
            fila = await (await con.execute(
                "UPDATE asignaturas SET precio = %(nuevo)s, modificado_por = %(por)s "
                "WHERE id = %(id)s AND precio = %(esperado)s RETURNING precio",
                {"nuevo": nuevo, "por": quien["nombre"], "id": s["id"], "esperado": esperado})).fetchone()
            tx = (await (await con.execute("SELECT txid_current()")).fetchone())[0]
    if fila is None:
        return {"ok": False, "mensaje": "¡Te han adelantado! Prueba otra vez"}
    s["precio"], s["lider"] = nuevo, quien["nombre"]
    s["pujadores"].add(quien["nombre"])
    if s["fin"] - time.time() < ULTIMOS_SEGUNDOS:
        s["fin"] = time.time() + ULTIMOS_SEGUNDOS
    return {"ok": True, "tx": tx, "mensaje": f"Pujas {nuevo:.2f} €"}


@app.get("/api/vueltas")
async def vueltas():
    """El móvil escucha aquí cuándo su cambio ha vuelto desde Redis (por número de transacción)."""
    return sse(estado.moviles, [estado_subasta()])


@app.get("/api/mios")
async def mios(request: Request):
    return sorted(comprador(request)["creados"])


# ---------------------------------------------------------------------------
#  La pantalla grande
# ---------------------------------------------------------------------------
def comprobar(clave):
    if clave != CLAVE:
        raise HTTPException(403, "clave incorrecta")


@app.get("/pantalla", response_class=HTMLResponse)
async def pantalla(clave: str = ""):
    comprobar(clave)
    return (CARPETA / "pantalla.html").read_text(encoding="utf8")


@app.get("/api/pantalla/eventos")
async def eventos_pantalla(clave: str = ""):
    comprobar(clave)
    inicial = {"tipo": "estado", "tabla": list(estado.tabla.values()),
               "eventos": list(estado.eventos), "contador": estado.contador,
               "ranking": await leer_ranking(), "url": estado.url,
               "url_local": estado.url_local, "abierto": estado.abierto,
               "pausado": estado.pausado, "titular": TITULAR}
    return sse(estado.pantallas, [inicial, estado_subasta()], tamano=2000)


@app.post("/api/pantalla/control")
async def control(request: Request, clave: str = ""):
    comprobar(clave)
    datos = await request.json()
    if "pausado" in datos:
        estado.pausado = bool(datos["pausado"])
    if "abierto" in datos:
        estado.abierto = bool(datos["abierto"])
    if datos.get("url"):
        estado.url = datos["url"].strip()
        enviar(estado.pantallas, {"tipo": "url", "url": estado.url})
    return {"pausado": estado.pausado, "abierto": estado.abierto, "url": estado.url}


@app.post("/api/pantalla/subasta")
async def lanzar_subasta(request: Request, clave: str = ""):
    comprobar(clave)
    datos = await request.json()
    if datos.get("cerrar"):
        if estado.subasta and estado.subasta["estado"] == "activa":
            estado.subasta["fin"] = time.time()     # el reloj la cierra y adjudica
        elif estado.subasta:
            estado.subasta = None
            enviar_subasta()
        return {"ok": True}
    salida = float(datos.get("salida", 5))
    duracion = float(datos.get("segundos", 60))
    async with pool.connection() as con:            # sale a subasta: también es un UPDATE
        fila = await (await con.execute(
            "UPDATE asignaturas SET precio = %s, modificado_por = 'Sale a subasta' "
            "WHERE id = %s RETURNING nombre", (salida, int(datos["id"])))).fetchone()
    if fila is None:
        raise HTTPException(404, "no existe esa asignatura")
    estado.subasta = {"id": int(datos["id"]), "nombre": fila[0], "salida": salida, "precio": salida,
                      "lider": None, "historial": [], "n_pujas": 0, "pujadores": set(), "estado": "activa",
                      "duracion": duracion, "fin": time.time() + duracion}
    enviar_subasta()
    return {"ok": True}


@app.get("/qr.svg")
async def qr(url: str = ""):
    destino = url or estado.url or estado.url_local or "http://localhost:8000"
    imagen = qrcode.make(destino, image_factory=qrcode.image.svg.SvgPathImage, border=1)
    salida = io.BytesIO()
    imagen.save(salida)
    return Response(salida.getvalue(), media_type="image/svg+xml")


def sse(colas, iniciales, tamano=200):
    cola = asyncio.Queue(maxsize=tamano)
    for mensaje in iniciales:
        cola.put_nowait(f"data: {json.dumps(mensaje, ensure_ascii=False)}\n\n")
    colas.add(cola)

    async def flujo():
        yield ":" + " " * 2048 + "\n\n"            # relleno: algunos proxies retienen los primeros KB
        try:
            while True:
                try:
                    yield await asyncio.wait_for(cola.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": latido\n\n"        # mantiene viva la conexión (túnel, proxies)
        finally:
            colas.discard(cola)

    return StreamingResponse(flujo(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
