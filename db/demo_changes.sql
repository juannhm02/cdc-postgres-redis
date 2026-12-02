-- =====================================================================
--  demo_changes.sql · cambios fáciles de reconocer para la demostración
--  Cada sentencia va en su propia transacción y hay una pausa entre ellas
--  para que en el consumidor se vean llegar de una en una.
-- =====================================================================
\set ON_ERROR_STOP on

\echo
\echo '1/5 · INSERT  → una asignatura nueva: Taller de CDC con Debezium'
INSERT INTO asignaturas (nombre, area, precio, plazas, modificado_por)
VALUES ('Taller de CDC con Debezium', 'Datos', 12.90, 20, 'demo_changes.sql');
SELECT pg_sleep(2) \g /dev/null

\echo '2/5 · UPDATE  → sube el precio de Deep Learning: 30,00 → 35,50'
UPDATE asignaturas SET precio = 35.50, modificado_por = 'demo_changes.sql'
WHERE nombre = 'Deep Learning';
SELECT pg_sleep(2) \g /dev/null

\echo '3/5 · UPDATE  → 5 matrículas en MLOps: plazas 30 → 25'
UPDATE asignaturas SET plazas = plazas - 5, modificado_por = 'demo_changes.sql'
WHERE nombre = 'MLOps';
SELECT pg_sleep(2) \g /dev/null

\echo '4/5 · DELETE  → se retira el Taller de CDC con Debezium'
DELETE FROM asignaturas WHERE nombre = 'Taller de CDC con Debezium';
SELECT pg_sleep(2) \g /dev/null

\echo '5/5 · ROLLBACK → Ética gratis... pero se deshace: NO debe aparecer en Redis'
BEGIN;
UPDATE asignaturas SET precio = 0, modificado_por = 'demo_changes.sql'
WHERE nombre = 'Ética y legislación en IA';
ROLLBACK;

\echo
\echo 'Hecho: 4 eventos confirmados (1 INSERT, 2 UPDATE, 1 DELETE) y 1 ROLLBACK que no llega.'
