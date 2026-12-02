# Extra para la clase: Matrícula del Máster en vivo

No forma parte de lo que pide el enunciado: es un añadido para que la clase participe en la demostración. La parte obligatoria sigue siendo la del README principal.

Los compañeros escanean un QR, se matriculan en asignaturas del máster desde el móvil, proponen optativas, suben o bajan precios y pujan por la última plaza de una asignatura. Cada cambio llega en directo a la pantalla grande. Los nombres son los de los profesores (al azar) y, cuando se acaban, profesores inventados («Prof. Noapruebanadie»).

## Una regla que lo hace defendible

- **La tienda del móvil solo escribe en PostgreSQL** (INSERT, UPDATE, DELETE). No sabe que Redis existe: es "la aplicación" de siempre.
- **La pantalla nunca consulta PostgreSQL**. Todo lo que enseña sale del Redis Stream que escribe Debezium, leído con grupos de consumidores.

Así, cada cosa que se ve demuestra algo del CDC:

| Lo que se ve | Lo que demuestra |
|---|---|
| El móvil dice «✓ tu cambio ha dado la vuelta en 0,1 s» | El recorrido completo: COMMIT → WAL → Debezium → Redis → consumidor (se identifica por el número de transacción, `txId`) |
| La tabla en mosaico se rehace sola | Aplicar los eventos en orden reconstruye la tabla: la película → la foto (S6) |
| Pausa con la tecla **P**: el lag sube y el ranking sigue | Cada grupo lee el mismo Stream a su ritmo; al reanudar no se pierde nada |
| Ranking de matrículas con `ZINCRBY` | Consumidor idempotente: cada evento se suma una vez (`SADD` de su id), como en la S6 |
| Grupos `consola`, `pantalla`, `ranking` con su lag | `XINFO GROUPS` en directo |

## La subasta

Desde la pantalla grande, **clic en cualquier asignatura** del mosaico → su última plaza sale a subasta (5 € de salida, 60 s). Cada persona tiene **50 € de saldo** (solo paga si gana) y puja **+0,50 €, +1 € o +5 €** desde el móvil. Si alguien puja en los últimos 10 s, el reloj vuelve a 10 s («a la una, a las dos…»). `Esc` la termina antes.

Cómo encaja con el CDC:

| Momento | Qué pasa en PostgreSQL | Qué demuestra |
|---|---|---|
| Sale a subasta | `UPDATE … SET precio = 5` | Es un cambio más: llega por el WAL |
| Cada puja | `UPDATE … SET precio = nuevo WHERE id = … AND precio = el que viste` | La pantalla sabe el líder y el precio **por el evento**, no consultando la tabla |
| Dos pujas a la vez | Solo una cumple el `WHERE`; la otra no cambia ninguna fila | La puja rechazada **no cambia ninguna fila**: no hay nada que Debezium pueda convertir en evento, así que no llega al Stream («¡te han adelantado!») |
| Adjudicado | `UPDATE … SET plazas = plazas - 1, modificado_por = 'Adjudicado a …'` | El cierre también es un evento (y suma en el ranking) |
| El giro final | El `modificado_por` dice «Adjudicado a Mister Podadera · la había ganado …» | La broma también viaja por CDC: es otro UPDATE |

**The teacher always wins:** al acabar, la pantalla anuncia al ganador de la puja, lo tacha («…un momento…») y adjudica la plaza a **Mister Podadera ★**. Ese nombre no se reparte al azar: solo lo recibe quien escanee el QR que sale con la tecla `T` (pensado para el profesor de la asignatura), con el mismo saldo que los demás. Para desactivar el giro: `MERCADO_GIRO_TITULAR=0` en el `.env`.

Mientras hay subasta, la tienda solo deja pujar.

## Arrancar

Con el entorno principal ya en marcha (`docker compose up -d`):

```bash
bash extra/mercado/arrancar.sh            # mismo WiFi: el QR lleva la IP del portátil
bash extra/mercado/arrancar.sh --tunel    # URL pública https: los móviles entran con sus datos
```

En Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1          # mismo WiFi
powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1 -Tunel   # URL pública
```

La primera vez, Windows puede preguntar si deja a Docker aceptar conexiones de la red: dile que sí (red privada) para que los móviles del mismo WiFi lleguen.

Se abre la pantalla grande en `http://localhost:8000/pantalla?clave=…` (la clave es `MERCADO_CLAVE` del `.env`).

**En la pantalla:** clic en una asignatura lanza una subasta · `T` enseña el QR del profesor de la asignatura (**Mister Podadera ★**, en dorado) · `Esc` la termina · `P` pausa o reanuda el consumidor de la pantalla · `M` abre o cierra el mercado · `U` cambia la URL del QR a mano · `F` pantalla completa.

**La red de la universidad:** si el WiFi no deja que los móviles vean el portátil, usa `--tunel` (Cloudflare Quick Tunnel, sin cuenta). Si tampoco hay internet, comparte datos desde un móvil y conecta el portátil y los móviles a esa red.

## Parar

```bash
docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml --profile tunel down
```

## Límites para que no se desmadre

- Nombres automáticos y sin repetir (`nombres.txt`): no hay texto libre que pueda salir en el proyector.
- Como mucho unos 2 cambios por segundo por móvil y 3 optativas propuestas por persona.
- Solo se pueden retirar las optativas propias; las 14 asignaturas del máster no se pueden borrar.
- La pantalla y sus botones piden la clave del `.env`.
