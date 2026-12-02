# CDC: de PostgreSQL a Redis Streams con Debezium

Cada cambio confirmado en una tabla de PostgreSQL (INSERT, UPDATE o DELETE) se lee del **WAL**, se convierte en un evento y llega a un **Redis Stream**, donde un consumidor en Python lo enseña al momento. Sin Kafka, sin triggers y sin consultar la tabla cada X segundos.

```
 demo_changes.sql ──► PostgreSQL ──WAL──► Debezium Server ──XADD──► Redis Stream ──XREADGROUP──► consumer.py
                    (asignaturas) pgoutput  (conector CDC)          cdc.public.asignaturas         (grupo "consola")
```

Datos: las 14 asignaturas del Máster en IA, con su precio y sus plazas (inventados para la demo).

| Pieza | Versión |
|---|---|
| PostgreSQL | `postgres:17.12-alpine` |
| Debezium Server | `quay.io/debezium/server:3.7.1.Final` |
| Redis | `redis:8.6.6-alpine` |
| Python | 3.10 o superior (`redis` 8.2.0, `rich` 15.0.0) |

---

## 1. Puesta en marcha rápida (un comando)

Necesitas **Docker Desktop** abierto, **Python 3.10+** y unos 5 GB libres en disco.

```bash
git clone <url-del-repositorio> cdc-postgres-redis
cd cdc-postgres-redis
```

| | Mac / Linux | Windows (PowerShell) |
|---|---|---|
| **Arrancar y comprobarlo todo** | `bash scripts/probar.sh` | `powershell -ExecutionPolicy Bypass -File scripts\probar.ps1` |
| **Consumidor** (otra terminal) | `bash scripts/consumidor.sh --solo-cambios` | `powershell -ExecutionPolicy Bypass -File scripts\consumidor.ps1 --solo-cambios` |
| **Dejarlo limpio para presentar** | `bash scripts/reiniciar.sh --tunel` | `powershell -ExecutionPolicy Bypass -File scripts\reiniciar.ps1 -Tunel` |
| **Extra: matrícula en vivo** | `bash extra/mercado/arrancar.sh --tunel` | `powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1 -Tunel` |

`probar` crea el `.env`, arranca todo **desde cero** (borra datos anteriores), espera la foto inicial, ejecuta `demo_changes.sql`, comprueba que el ROLLBACK no llega y que no se pierde nada si Debezium se cae. Cada paso sale con OK o con un error, y todo queda en `prueba.log`. La primera vez descarga las imágenes (Debezium ocupa unos 600 MB).

`reiniciar` borra los datos de las pruebas y deja las 14 asignaturas originales, sin ejecutar `demo_changes.sql` (eso se hace en directo). Con `--tunel` / `-Tunel` arranca también la matrícula en vivo.

`consumidor` prepara el entorno de Python la primera vez y arranca `consumer.py`.

## 2. Paso a paso (lo mismo, a mano)

```bash
cp .env.example .env                 # en Windows: copy .env.example .env
docker compose up -d                 # arranca PostgreSQL, Redis y Debezium
docker compose ps                    # los tres en "running" (postgres y redis "healthy")
```

Debezium tarda unos 10–20 s en arrancar: hace una **foto inicial** de la tabla (14 eventos) y se queda escuchando el WAL.

En otra terminal, el consumidor:

```bash
cd consumer
python3 -m venv .venv
source .venv/bin/activate            # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
python consumer.py
```

Primero pasan en gris las 14 filas de la foto inicial y después se queda esperando cambios.
Para ver solo los cambios: `python consumer.py --solo-cambios`.

## 3. La demostración

**Ejecutar los cambios** (en un tercer terminal, desde la carpeta del proyecto):

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /sql/demo_changes.sql'
```

`demo_changes.sql` hace, con 2 segundos entre cada uno:

| # | Sentencia | Qué se ve en el consumidor |
|---|---|---|
| 1 | INSERT de *Taller de CDC con Debezium* | Recuadro verde con la fila nueva |
| 2 | UPDATE del precio de *Deep Learning* | Recuadro amarillo: `precio 30,00 € → 35,50 €` |
| 3 | UPDATE de las plazas de *MLOps* (5 matrículas) | Recuadro amarillo: `plazas 30 → 25` |
| 4 | DELETE de *Taller de CDC con Debezium* | Recuadro rojo con la fila borrada |
| 5 | *Ética* gratis dentro de `BEGIN … ROLLBACK` | **Nada**: lo deshecho no llega al WAL como cambio confirmado |

Debajo de cada recuadro: el id de la entrada en el Stream, el **LSN** (posición en el WAL), el id de transacción y el tiempo desde el COMMIT (en torno a 0,1–0,5 s).

**Mirar el Stream con redis-cli:**

```bash
docker compose exec redis redis-cli XLEN cdc.public.asignaturas              # cuántos eventos hay
docker compose exec redis redis-cli XREVRANGE cdc.public.asignaturas + - COUNT 1   # el último evento
docker compose exec redis redis-cli XINFO GROUPS cdc.public.asignaturas      # grupos: pending y lag
```

**Un cambio a mano**, para probar lo que quieras:

```bash
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```
```sql
UPDATE asignaturas SET plazas = plazas - 1, modificado_por = 'a mano' WHERE nombre = 'Deep Learning';
```

## 4. Intentad romperlo (pruebas de fiabilidad)

| Prueba | Cómo | Qué pasa y por qué |
|---|---|---|
| Consumidor caído | `Ctrl+C` en el consumidor, ejecuta cambios, mira `XINFO GROUPS` (sale `lag` > 0) y vuelve a lanzar `python consumer.py` | Recibe todo lo que se perdió: el grupo recuerda su `last-delivered-id` |
| Debezium caído | `docker compose stop debezium`, haz cambios, `docker compose start debezium` | Llegan todos: el *replication slot* obliga a PostgreSQL a guardar el WAL que Debezium no ha confirmado, y el offset (guardado en Redis) dice por dónde iba. No repite la foto inicial |
| Transacción deshecha | `BEGIN; UPDATE …; ROLLBACK;` | No llega nada: solo se publican cambios confirmados |

Para ver el slot desde PostgreSQL:

```sql
SELECT slot_name, plugin, active,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)) AS wal_pendiente
FROM pg_replication_slots;
```

## 5. Detener

```bash
docker compose down          # para todo y conserva los datos (tabla, Stream y offsets)
docker compose down -v       # para todo y BORRA los volúmenes: la próxima vez empieza de cero
```

---

## Cómo funciona

### Qué es CDC y qué papel tiene el WAL

**CDC (Change Data Capture)** es capturar cada cambio de una base de datos y publicarlo como un evento, en el orden en que ocurrió.

PostgreSQL ya escribe cada cambio confirmado en el **WAL** (*Write-Ahead Log*) antes de tocar las tablas: es el registro que usa para recuperarse de una caída y para las réplicas. Con `wal_level=logical`, el WAL guarda además lo necesario para reconstruir las filas cambiadas. El plugin **pgoutput** (incluido en PostgreSQL) traduce ese registro binario en cambios por fila: tabla, operación, valores de antes y de después.

Por eso CDC desde el WAL es mejor que las alternativas:

- **Consultar la tabla cada X segundos** (la carga incremental con marca de agua de la sesión 5) no ve los DELETE, se pierde los estados intermedios y carga la base de datos.
- **Un trigger que escribe en Redis** mete el envío dentro de la transacción: si Redis va lento, la aplicación va lenta, y si falla, hay que decidir qué hacer con la transacción.
- **El WAL** ya existe, está ordenado, solo contiene lo confirmado y leerlo no toca la tabla.

### El recorrido de un cambio

1. `UPDATE asignaturas SET precio = 35.50 WHERE nombre = 'Deep Learning'` y `COMMIT`.
2. PostgreSQL escribe el cambio en el WAL con su **LSN** (posición en el registro).
3. La **publicación** `dbz_publication` dice qué tablas se pueden leer; el **replication slot** `debezium_slot` marca hasta dónde ha leído Debezium (y obliga a PostgreSQL a conservar el WAL desde ahí).
4. **Debezium Server** recibe el cambio por el protocolo de replicación lógica (pgoutput) y lo convierte en un evento JSON con `before`, `after`, `op` y `source`.
5. Lo añade al Stream `cdc.public.asignaturas` con **XADD** (nombre: `prefijo.esquema.tabla`) y guarda su offset en Redis.
6. **consumer.py** lo lee con **XREADGROUP** dentro del grupo `consola`, lo pinta y lo confirma con **XACK**.

### Por qué un Redis Stream y no Pub/Sub

| | Pub/Sub | Stream |
|---|---|---|
| Si el consumidor no está conectado | El mensaje se pierde | Se queda guardado en el Stream |
| Si el consumidor se reinicia | Empieza desde ahora | El grupo recuerda hasta dónde leyó |
| Confirmación | No hay | `XACK`; lo no confirmado queda en `XPENDING` y se reentrega |
| Varios consumidores | Todos reciben todo, en ese instante | Cada grupo lee a su ritmo, desde donde quiera |
| Volver a leer el historial | Imposible | `XRANGE` |

Un cambio de base de datos no se puede perder: es lo mismo que en la sesión 6, *mejor entregar dos veces que perder un evento*. Pub/Sub es un aviso al aire; un Stream es un registro de solo añadir, ordenado y persistente.

### Anatomía de un evento

```json
{
  "before": { "id": 2, "nombre": "Deep Learning", "precio": "30.00", "plazas": 30, "...": "..." },
  "after":  { "id": 2, "nombre": "Deep Learning", "precio": "35.50", "plazas": 30, "...": "..." },
  "source": { "connector": "postgresql", "db": "tienda", "table": "asignaturas",
              "txId": 749, "lsn": 26665776, "ts_ms": 1796209230000, "snapshot": "false" },
  "op": "u",
  "ts_ms": 1796209230100
}
```

| Campo | Significado |
|---|---|
| `op` | `r` = lectura de la foto inicial, `c` = INSERT, `u` = UPDATE, `d` = DELETE |
| `before` | La fila antes del cambio (`null` en INSERT) |
| `after` | La fila después (`null` en DELETE) |
| `source.lsn` | Posición del cambio en el WAL |
| `source.txId` | Transacción de PostgreSQL |
| `source.ts_ms` | Cuándo se confirmó en PostgreSQL |

En el Stream, cada entrada tiene los campos `key` (la clave primaria, `{"id":2}`) y `value` (el evento), más unas cabeceras de Debezium (`__DEBEZIUM.CONTEXT.*`: nombre del conector, tarea y ejecución) que el consumidor ignora.

### Decisiones de diseño

| Decisión | Dónde | Por qué |
|---|---|---|
| `wal_level=logical` | `compose.yaml` | Sin esto, el WAL no tiene información para reconstruir filas |
| `REPLICA IDENTITY FULL` | `db/init.sql` | Que `before` traiga la fila entera en UPDATE y DELETE, no solo el id |
| Publicación creada a mano | `db/init.sql` | Se ve explícitamente qué tabla se publica |
| `plugin.name=pgoutput` | `application.properties` | Viene con PostgreSQL; no hay que instalar nada |
| `decimal.handling.mode=string` | `application.properties` | El precio llega como `"21.50"` exacto y no como bytes en base64 |
| Offsets en Redis | `application.properties` | Si Debezium se reinicia, sigue por donde iba |
| `tombstones.on.delete=false` | `application.properties` | El evento "lápida" tras un DELETE solo tiene sentido en Kafka |
| `appendonly yes` | `compose.yaml` | El Stream sobrevive a un reinicio de Redis |
| Grupo de consumidores + `XACK` | `consumer.py` | Retomar donde se dejó y no perder eventos |

En producción se usaría un usuario de PostgreSQL solo con permisos de `REPLICATION` y `SELECT`; aquí se reutiliza el de `.env` para que el ejemplo sea corto. Otro detalle de producción: si Debezium está parado mucho tiempo, el slot sigue guardando WAL y el disco crece; hay que vigilarlo.

## Extra para la clase: la matrícula en vivo

En `extra/mercado/` hay un añadido opcional para la presentación: los compañeros se matriculan desde el móvil (QR), pujan por la última plaza de una asignatura y cada cambio llega por CDC a una pantalla grande que reconstruye la tabla **solo con eventos del Stream**, con su ranking y el lag de cada grupo. No hace falta para la parte obligatoria. Instrucciones en [`extra/mercado/README.md`](extra/mercado/README.md).

## Problemas frecuentes

| Síntoma | Solución |
|---|---|
| `port is already allocated` | Cambia `POSTGRES_PORT` o `REDIS_PORT` en `.env` |
| El consumidor no recibe nada | `docker compose logs debezium`: tiene que aparecer el conector arrancado y la foto terminada |
| En Mac (Apple Silicon): `no matching manifest for linux/arm64` | Añade `platform: linux/amd64` al servicio `debezium` en `compose.yaml` (Docker Desktop lo emula) |
| Quiero empezar de cero | `docker compose down -v` y `docker compose up -d` |

## Estructura

```
cdc-postgres-redis/
├── README.md
├── compose.yaml                  PostgreSQL + Redis + Debezium Server
├── .env.example                  variables (sin contraseñas reales)
├── db/
│   ├── init.sql                  tabla asignaturas, REPLICA IDENTITY FULL y publicación
│   └── demo_changes.sql          INSERT, UPDATE, DELETE y un ROLLBACK
├── debezium/
│   └── application.properties    origen PostgreSQL, destino Redis Stream
├── consumer/
│   ├── consumer.py               XREADGROUP + XACK, cambios en color
│   └── requirements.txt
├── scripts/                      probar y consumidor, en .sh (Mac/Linux) y .ps1 (Windows)
└── extra/mercado/                opcional: matrícula en vivo (móvil + pantalla grande)
```
