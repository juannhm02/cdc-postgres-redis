"""
consumer.py · Lee el Redis Stream que escribe Debezium y enseña cada cambio.

    python consumer.py                 grupo "consola", empieza por el principio
    python consumer.py --solo-cambios  oculta las filas de la foto inicial
    python consumer.py --grupo otro    otro grupo: vuelve a leerlo todo a su ritmo

Cómo lee:
  · XREADGROUP con un grupo de consumidores: Redis recuerda hasta dónde ha
    leído el grupo, así que si paras el consumidor y lo vuelves a arrancar,
    sigue justo donde lo dejó.
  · XACK después de mostrar cada evento: sin confirmación, el evento se queda
    pendiente y se vuelve a entregar al reiniciar (mejor dos veces que ninguna).
"""
import argparse
import json
import os
import time

import redis
from rich.console import Console, Group
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

STREAM = os.getenv("CDC_STREAM", "cdc.public.asignaturas")
OPERACIONES = {            # op de Debezium → (nombre, color)
    "c": ("INSERT", "green"),
    "u": ("UPDATE", "yellow"),
    "d": ("DELETE", "red"),
    "r": ("SNAPSHOT", "grey50"),
}

consola = Console()
estado = {"foto": 0, "anunciada": False}


def anunciar_foto():
    """Una línea que separa la foto inicial de los cambios en directo (una sola vez)."""
    if estado["foto"] and not estado["anunciada"]:
        consola.print(Rule(f"[grey70]foto inicial: {estado['foto']} filas · "
                           f"a partir de aquí, cambios en directo[/]"))
        estado["anunciada"] = True


# ---------------------------------------------------------------------------
#  Leer el evento de una entrada del Stream
# ---------------------------------------------------------------------------
def leer_evento(campos):
    """Debezium escribe cada cambio como una entrada con los campos key y value
    (formato extended). Value es el evento en JSON: before, after, source, op."""
    valor = campos.get("value") or next(iter(campos.values()), None)
    if valor in (None, "", "default"):        # sin contenido (tombstone)
        return None
    return json.loads(valor)


def euros(valor):
    return f"{float(valor):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def mostrar(campo, valor):
    if valor is None:
        return "—"
    return euros(valor) if campo == "precio" else str(valor)


# ---------------------------------------------------------------------------
#  Pintar cada tipo de cambio
# ---------------------------------------------------------------------------
def tabla_fila(fila, estilo=""):
    tabla = Table.grid(padding=(0, 2))
    tabla.add_column(style="bold")
    tabla.add_column(style=estilo)
    for campo, valor in fila.items():
        tabla.add_row(campo, mostrar(campo, valor))
    return tabla


def tabla_diferencias(antes, despues):
    tabla = Table.grid(padding=(0, 2))
    tabla.add_column(style="bold")
    tabla.add_column(style="red strike")
    tabla.add_column()
    tabla.add_column(style="green bold")
    for campo, nuevo in despues.items():
        viejo = antes.get(campo) if antes else None
        if viejo != nuevo and campo != "modificado_por":   # quién cambió, va aparte
            tabla.add_row(campo, mostrar(campo, viejo), "→", mostrar(campo, nuevo))
    return tabla


def pie(id_entrada, evento):
    origen = evento.get("source", {})
    partes = [f"stream id {id_entrada}", f"lsn {origen.get('lsn')}", f"tx {origen.get('txId')}"]
    if origen.get("ts_ms"):
        latencia = time.time() * 1000 - origen["ts_ms"]
        if latencia < 10_000:
            partes.append(f"{latencia / 1000:.1f} s desde el COMMIT")
        else:                         # el consumidor estaba parado: el evento esperó en el Stream
            partes.append(f"esperó {latencia / 1000:.0f} s en el Stream")
    return " · ".join(partes)


def pintar(id_entrada, evento, solo_cambios):
    op = evento["op"]
    nombre, color = OPERACIONES.get(op, (op, "white"))
    antes, despues = evento.get("before"), evento.get("after")

    if op == "r":                                         # foto inicial
        estado["foto"] += 1
        if not solo_cambios:
            consola.print(Text(f"  {nombre:<9}#{despues['id']:<3} {despues['nombre'][:44]:<45}"
                               f"{euros(despues['precio']):>10}   plazas {despues['plazas']}",
                               style=color))
        return

    anunciar_foto()
    fila = despues or antes
    titulo = f"[bold {color}] {nombre} [/] {fila['nombre']}  (id {fila['id']})"
    if op == "c":
        cuerpo = tabla_fila(despues, "green")
    elif op == "u":
        diferencias = tabla_diferencias(antes, despues)
        if not diferencias.rows:      # UPDATE que deja los mismos valores: igual pasa por el WAL
            diferencias = Text("ningún valor cambia (el UPDATE se registra igual en el WAL)", style="yellow")
        cuerpo = Group(diferencias,
                       Text(f"por {despues.get('modificado_por')}", style="grey70"))
    else:
        cuerpo = tabla_fila(antes, "red strike")
    consola.print(Panel(cuerpo, title=titulo, title_align="left", border_style=color, width=min(consola.width, 92),
                        subtitle=f"[grey70]{pie(id_entrada, evento)}[/]", subtitle_align="right"))


# ---------------------------------------------------------------------------
#  Bucle principal: XREADGROUP → pintar → XACK
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Consumidor del Redis Stream de Debezium")
    parser.add_argument("--grupo", default="consola")
    parser.add_argument("--nombre", default="consumidor-1")
    parser.add_argument("--solo-cambios", action="store_true", help="oculta la foto inicial")
    args = parser.parse_args()

    r = redis.Redis(host=os.getenv("REDIS_HOST", "localhost"),
                    port=int(os.getenv("REDIS_PORT", "6379")), decode_responses=True)
    try:
        r.ping()
    except redis.ConnectionError:
        consola.print("[red]Redis no responde.[/] ¿Has hecho [bold]docker compose up -d[/]?")
        return

    # El grupo empieza en "0": lee también lo que ya estaba en el Stream.
    try:
        r.xgroup_create(STREAM, args.grupo, id="0", mkstream=True)
    except redis.ResponseError as error:
        if "BUSYGROUP" not in str(error):                 # el grupo ya existía
            raise

    consola.print(Panel(f"Leyendo [bold]{STREAM}[/] · grupo [bold]{args.grupo}[/] · "
                        f"consumidor [bold]{args.nombre}[/]\n[grey70]Ctrl+C para salir[/]",
                        border_style="cyan"))

    contador = {op: 0 for op in OPERACIONES}
    desde = "0"            # primero, lo que quedó pendiente (sin XACK) de la última vez
    try:
        while True:
            respuesta = r.xreadgroup(args.grupo, args.nombre, {STREAM: desde},
                                     count=50, block=2000)
            entradas = respuesta[0][1] if respuesta else []
            if desde == "0" and not entradas:
                desde = ">"                               # pendientes hechos: ahora, lo nuevo
                continue
            if not entradas:
                anunciar_foto()                           # sin más eventos: la foto ha terminado
            for id_entrada, campos in entradas:
                evento = leer_evento(campos)
                if evento:
                    pintar(id_entrada, evento, args.solo_cambios)
                    contador[evento["op"]] = contador.get(evento["op"], 0) + 1
                r.xack(STREAM, args.grupo, id_entrada)    # confirmado: no se repite
    except KeyboardInterrupt:
        resumen = " · ".join(f"{OPERACIONES[op][0]} {n}" for op, n in contador.items() if n)
        consola.print(f"\n[cyan]Hasta luego.[/] Procesados: {resumen or 'ninguno'}")


if __name__ == "__main__":
    main()
