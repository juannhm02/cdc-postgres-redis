-- =====================================================================
--  init.sql · se ejecuta una sola vez, la primera vez que arranca PostgreSQL
--  Crea la tabla que vamos a vigilar y la publicación que lee Debezium.
-- =====================================================================

-- 1. La tabla: las asignaturas del Máster en IA, con su precio y sus plazas
CREATE TABLE asignaturas (
    id              SERIAL PRIMARY KEY,
    nombre          TEXT          NOT NULL UNIQUE,
    area            TEXT          NOT NULL,
    precio          NUMERIC(10,2) NOT NULL CHECK (precio >= 0),
    plazas          INTEGER       NOT NULL CHECK (plazas >= 0),
    modificado_por  TEXT          NOT NULL DEFAULT 'init.sql'
);

-- 2. REPLICA IDENTITY FULL: el WAL guarda la fila ENTERA de antes en
--    los UPDATE y DELETE. Sin esto, el evento solo traería la clave
--    primaria en "before" y no podríamos enseñar "precio: 30,00 → 35,50".
ALTER TABLE asignaturas REPLICA IDENTITY FULL;

-- 3. La publicación: qué tablas puede leer el decodificador lógico (pgoutput).
--    Debezium se conecta a ella a través de un replication slot.
CREATE PUBLICATION dbz_publication FOR TABLE asignaturas;

-- 4. Los datos de partida (precios y plazas inventados para la demo)
INSERT INTO asignaturas (nombre, area, precio, plazas) VALUES
('Machine Learning',                                         'Aprendizaje automático', 32.00, 30),
('Deep Learning',                                            'Aprendizaje automático', 30.00, 30),
('Inteligencia artificial generativa',                       'Aprendizaje automático', 34.00, 25),
('MLOps',                                                    'Ingeniería',             28.00, 30),
('Almacenamiento, visualización y procesamiento de datos',   'Datos',                  26.00, 35),
('Optimización computacional avanzada',                      'Fundamentos',            24.00, 25),
('Visión artificial avanzada',                               'Aplicaciones',           29.00, 20),
('Robótica inteligente',                                     'Aplicaciones',           31.00, 20),
('Seguridad y criptografía con IA',                          'Aplicaciones',           27.00, 25),
('Productos y servicios de la IA',                           'Empresa',                22.00, 30),
('Ética y legislación en IA',                                'Sociedad',               18.00, 35),
('Metodología en investigación en IA',                       'Investigación',          16.00, 30),
('Prácticas académicas externas',                            'Empresa',                20.00, 15),
('Trabajo Fin de Máster',                                    'Investigación',          40.00, 30);
