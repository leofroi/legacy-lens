# LegacyLens — Documento de diseño

> Estado: borrador v0.1 (2026-12-06). Escrito en español para trabajarlo; se traduce al inglés antes de hacer público el repo (ver PLAN.md, etapa 9).

## 1. Qué es y por qué existe

LegacyLens es un asistente RAG para entender y modernizar bases de código legadas en **Classic ASP (VBScript)** y **Visual Basic 6**.

Muchas empresas siguen dependiendo de sistemas así: nadie quiere tocarlos, la gente que los escribió ya no está y no hay documentación. Antes de migrar hay que entender el sistema: qué hace cada página, dónde vive cada regla de negocio, qué tablas toca cada cosa y qué se rompe si se cambia algo.

LegacyLens responde preguntas como:

- "¿Dónde se calcula el descuento por cliente mayorista?"
- "¿Qué páginas escriben en la tabla `Pedidos`?"
- "¿Qué pasa si cambio la firma de `ValidarUsuario`?" (quién la llama)
- "Explicame qué hace `procesar_pago.asp`."

Además propone una versión en Python/FastAPI de una función, con sus supuestos y riesgos.

Todas las respuestas citan **archivo y líneas**. Un asistente de código que no muestra de dónde saca lo que dice no sirve para migrar.

### Lo que diferencia al proyecto (lo que tiene que quedar claro en el README)

1. **El fragmentado entiende el código.** Se parte por `Sub`/`Function`/`Property` y bloques `<% %>`, no cada N caracteres.
2. **Grafo de dependencias.** Se guardan `#include`, llamadas entre funciones y tablas SQL leídas o escritas, y se usan para expandir el contexto.
3. **Búsqueda híbrida + reranking.** Vectorial (pgvector) + texto completo (tsvector + trigramas para identificadores), fusionadas con RRF y reordenadas con un reranker.
4. **Todo se mide.** Hay un dataset de evaluación escrito a mano, métricas de recuperación y de generación, y una tabla comparativa de estrategias en el README.
5. **Costos y latencias visibles.** Cada consulta registra tiempo por etapa, tokens y costo.
6. **Seguridad básica.** Las credenciales hardcodeadas (muy comunes en ASP clásico) se enmascaran antes de mandar código a un LLM.

## 2. Alcance

### Dentro (v1)
- Ingesta de un repositorio local (carpeta) con archivos `.asp`, `.inc`, `.asa`, `.bas`, `.cls`, `.frm`, `.ctl`, `.vbp`.
- Parser propio de unidades de código y dependencias.
- Índice en PostgreSQL + pgvector.
- API FastAPI: ingesta, preguntas, detalle de unidades, grafo, modernización.
- Harness de evaluación reproducible y tabla de resultados.
- UI mínima (React + Vite, en JavaScript) con respuesta y visor de código citado.
- `docker-compose` para levantar todo.

### Fuera (por ahora)
- Ejecutar o verificar el código Python generado.
- Soporte de VB.NET, ASP.NET o COM+ binario.
- Multiusuario y autenticación (eso es el proyecto 3).
- Deploy productivo. A lo sumo una demo pública con límite de uso.

## 3. Arquitectura

```
                ┌──────────────┐
  repo local ──▶│   Ingesta    │  1. recorrer archivos  2. parsear unidades
                │  (CLI + API) │  3. extraer dependencias  4. enmascarar secretos
                └──────┬───────┘  5. resumen contextual (LLM)  6. embeddings
                       ▼
              ┌──────────────────┐
              │ PostgreSQL 16    │  code_units (vector + tsvector + trigramas)
              │ + pgvector       │  edges (calls / includes / reads / writes)
              │ + pg_trgm        │  eval_*, query_logs
              └──────┬───────────┘
                     ▼
   pregunta ──▶ ┌────────────────────────────────────────────────────┐
                │ Recuperación                                        │
                │  a) análisis de la consulta (identificadores, tablas)│
                │  b) búsqueda vectorial (top 40)                     │
                │  c) búsqueda texto completo + trigramas (top 40)    │
                │  d) fusión RRF                                      │
                │  e) reranking (top 8)                               │
                │  f) expansión por grafo (1 salto, con presupuesto)  │
                └──────┬─────────────────────────────────────────────┘
                       ▼
                ┌──────────────┐
                │ Generación   │  respuesta con citas [archivo:línea-línea]
                │ + verificación│  se valida que cada cita exista y esté recuperada
                └──────┬───────┘
                       ▼
            respuesta + citas + chunks + tiempos + costo  ──▶  UI / API
```

## 4. Ingesta y parser

### 4.1 Por qué un parser propio
Para VBScript y VB6 no hay gramáticas maduras y mantenidas comparables a las de Python o JS (verificado en la etapa 1, diciembre de 2026: las gramáticas tree-sitter de VBScript, VB6 y VBA que hay en GitHub tienen 5 estrellas o menos, varias no tienen licencia y ninguna maneja ASP mezclado con HTML). La estructura de estos lenguajes es muy regular (`Sub ... End Sub`, `Function ... End Function`, `<% ... %>`), así que alcanza una **máquina de estados línea por línea**, con tests de fixtures escritos a mano que imitan los patrones de los repos de ejemplo (no se copian: son GPL y este repo es MIT). Ventajas: menos dependencias y control total sobre los casos raros.

### 4.2 Unidades (`code_units`)
| Tipo (`kind`) | Origen |
|---|---|
| `procedure` | `Sub`, `Function`, `Property Get/Let/Set` (VBScript y VB6) |
| `asp_block` | Código de servidor en `<% %>` fuera de procedimientos, agrupado por página |
| `file_summary` | Un resumen por archivo (qué es la página o el módulo y qué incluye) |
| `form_event` | Handlers de eventos en `.frm` (`cmdGuardar_Click`, etc.) |

Si una unidad supera el límite de tokens (por ejemplo, 1.500), se parte en fragmentos con solapamiento, conservando la firma en cada fragmento. Para dimensionar fragmentos los tokens se estiman como caracteres ÷ 4; los tokens que se cobran salen del `usage` de cada proveedor.

Detalles de la etapa 1:
- `asp_block`: una unidad por región continua de código de servidor fuera de procedimientos; los fragmentos triviales (`<% end if %>`) se unen a la región vecina.
- `file_summary`: en la etapa 1 es determinístico (ruta, includes, procedimientos y tablas). El resumen con LLM llega en la etapa 6 (§4.5).
- `form_event`: `Sub <Control>_<Evento>` cuyo control está declarado en el bloque de diseñador del `.frm`/`.ctl`, o `Form_*` / `UserControl_*`.
- Los `.dsr` (diseñadores de ActiveReports / DataEnvironment) se ignoran en v1 y figuran como salteados en el reporte de ingesta.
- Lectura en `utf-8` con respaldo a `cp1252`. Los números de línea son los del archivo original.

Metadatos por unidad: `file_path`, `name`, `kind`, `language`, `start_line`, `end_line`, `signature`, `content_hash`.

### 4.3 Dependencias (`edges`)
| `edge_type` | Cómo se detecta |
|---|---|
| `includes` | `<!--#include file="..."-->` / `virtual="..."` |
| `calls` | Cualquier identificador fuera de strings y comentarios que coincida con un procedimiento conocido. Cubre `Call X`, `X(...)` y `X a, b` (VBScript permite llamar a un `Sub` sin paréntesis) |
| `reads_table` | SQL en strings: `SELECT ... FROM t`, `JOIN t`. Por variable se concatenan los literales en orden (`strSql = strSql & "..."`); lo que no es literal queda como `?` |
| `writes_table` | `INSERT INTO t`, `UPDATE t`, `DELETE FROM t` |

La resolución de llamadas es heurística (nombres duplicados, `Execute` dinámico). Se registra la confianza y se documenta la limitación.

- **Resolución de llamadas consciente de includes:** primero el mismo archivo, después los archivos incluidos (transitivamente), y por último el resto del repo con menor confianza si el nombre es ambiguo.
- **`includes`** une las unidades `file_summary` de ambos archivos. `file=` es relativo al archivo que incluye; `virtual=` es relativo a la raíz del repo.
- **Prefijos de tabla** (`" FROM " & strTablePrefix & "TOPICS"`): si la variable tiene una única asignación literal en el repo, se resuelve (`FORUM_TOPICS`); si no, se descarta el prefijo.
- **Variables con un valor fijo dentro de una unidad** (`namaTabel = "supplier"` en un handler VB6) se resuelven localmente; las variables de todo el repo que toman pocos valores distintos (`strActivePrefix`: `FORUM_` o `FORUM_A_`) generan un edge por valor con la confianza repartida.
- **Solo cuentan strings con forma de SQL** (empiezan con `SELECT`/`INSERT`/`UPDATE`/`DELETE`) asignados a una variable o pasados a una llamada de acceso a datos (`Execute`, `Open`, ...). Así se descartan HTML (`<select>`) y textos (`"Delete this topic?"`).
- **Limitaciones conocidas:** no se resuelven tablas pasadas como argumento a una capa genérica de acceso a datos (`updateData(tbl, ...)`, muy usada en el repo VB6: el grafo sí registra la llamada) ni tablas en variables con muchos valores. La recursión no se registra como `calls` (no se distingue de asignar el valor de retorno).
- Los edges no usan LLM, así que se recalculan completos en cada ingesta; el reindexado incremental (§4.6) solo evita volver a parsear archivos sin cambios.

### 4.4 Enmascarado de secretos
Antes de calcular embeddings o mandar algo al LLM se reemplazan connection strings, `Password=`, `pwd=` y claves que parezcan API keys por `***REDACTED***`. Hay tests específicos. El enmascarado **nunca cambia la cantidad de líneas** (las citas dependen de eso) y contempla credenciales partidas con continuación de línea `_`. Las constantes hexadecimales largas (por ejemplo, las de una implementación de SHA-256) no se tratan como claves.

### 4.5 Recuperación contextual
A cada unidad se le genera con el LLM un resumen de 2 o 3 líneas ("en `carrito.asp`, calcula el total con IVA y lee la tabla `Productos`"). Ese resumen se antepone al texto indexado. Se mide si mejora o no (ver evaluación).

### 4.6 Reindexado incremental
Se guarda `content_hash` por archivo y por unidad. Solo se reprocesa lo que cambió, y los embeddings se cachean por hash.

Desde la etapa 2: la tabla `embedding_cache` guarda cada vector con la clave (modelo, SHA-256 del texto exacto que se embebió). Si un archivo se reescribe y sus unidades cambian de id, el texto que no cambió sale de la cache y no se vuelve a pagar. Las ventanas fijas (config A) se rehacen solo para los archivos que cambiaron. El CLI confirma después de cada lote de embeddings, así que una corrida cortada se retoma sin perder lo ya pagado.

## 5. Modelo de datos (borrador)

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE repositories (
  id           SERIAL PRIMARY KEY,
  name         TEXT NOT NULL UNIQUE,
  source_path  TEXT NOT NULL,
  indexed_at   TIMESTAMPTZ
);

CREATE TABLE files (
  id           SERIAL PRIMARY KEY,
  repo_id      INT REFERENCES repositories(id) ON DELETE CASCADE,
  path         TEXT NOT NULL,
  language     TEXT NOT NULL,          -- vbscript_asp | vb6
  content_hash TEXT NOT NULL,
  UNIQUE (repo_id, path)
);

CREATE TABLE code_units (
  id            SERIAL PRIMARY KEY,
  file_id       INT REFERENCES files(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL,
  name          TEXT,
  signature     TEXT,
  start_line    INT NOT NULL,
  end_line      INT NOT NULL,
  part          INT,                   -- 1..n si la unidad se partió por tamaño
  content       TEXT NOT NULL,         -- ya enmascarado
  context_summary TEXT,                -- resumen contextual (LLM)
  search_text   TEXT NOT NULL,         -- nombre + identificadores separados (camelCase/snake) + comentarios
  search_tsv    TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', search_text)) STORED,
  embedding     VECTOR(1024),          -- voyage-code-3 (etapa 2)
  content_hash  TEXT NOT NULL
);
CREATE INDEX ON code_units USING hnsw (embedding vector_cosine_ops);

-- Ventanas fijas de ~800 tokens sobre el archivo entero: fragmentado de la config A.
CREATE TABLE window_chunks (
  id           SERIAL PRIMARY KEY,
  file_id      INT NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  start_line   INT NOT NULL,
  end_line     INT NOT NULL,
  content      TEXT NOT NULL,          -- ya enmascarado
  content_hash TEXT NOT NULL,
  embedding    VECTOR(1024)
);
CREATE INDEX ON window_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE embedding_cache (
  model      TEXT NOT NULL,
  text_hash  TEXT NOT NULL,            -- SHA-256 del texto exacto embebido
  embedding  VECTOR(1024) NOT NULL,
  PRIMARY KEY (model, text_hash)
);
CREATE INDEX ON code_units USING gin (search_tsv);
CREATE INDEX ON code_units USING gin (name gin_trgm_ops);

CREATE TABLE edges (
  id         SERIAL PRIMARY KEY,
  src_unit   INT REFERENCES code_units(id) ON DELETE CASCADE,
  dst_unit   INT REFERENCES code_units(id) ON DELETE CASCADE,  -- NULL si el destino es una tabla
  dst_table  TEXT,
  edge_type  TEXT NOT NULL,             -- calls | includes | reads_table | writes_table
  confidence REAL NOT NULL DEFAULT 1.0,
  CHECK ((dst_unit IS NULL) <> (dst_table IS NULL))
);

CREATE TABLE query_logs (
  id           SERIAL PRIMARY KEY,
  question     TEXT,
  config       JSONB,                   -- estrategia usada
  retrieved    JSONB,                   -- ids + scores por etapa
  answer       TEXT,
  timings_ms   JSONB,                   -- por etapa
  tokens_in    INT, tokens_out INT,
  cost_usd     NUMERIC(10,6),
  created_at   TIMESTAMPTZ DEFAULT now()
);
```

Notas:
- Se usa `'simple'` en el tsvector porque el código no es español ni inglés natural. El stemming rompería identificadores.
- `search_text` separa identificadores: `GetCustomerById` → `get customer by id GetCustomerById`.
- Las migraciones se hacen con Alembic. El SQL de arriba es la referencia.
- **El esquema crece con cada etapa:** la etapa 1 crea `repositories`, `files`, `code_units` (sin `embedding`, `context_summary` ni columnas de búsqueda) y `edges`. `embedding` se agrega en la etapa 2, cuando se conoce su dimensión; `search_text`/`search_tsv` en la etapa 4; `context_summary` en la etapa 6. Cada migración acompaña a la funcionalidad que la necesita.
- `code_units.part` (nullable) numera los fragmentos cuando una unidad se parte por tamaño.
- Lo que se embebe no es solo `content`: lleva un encabezado con archivo, tipo y nombre de la unidad (y la firma en las partes 2..n), o archivo y rango de líneas en las ventanas. `content` queda intacto para poder citarlo.
- `query_logs` guarda la estrategia, el k y los modelos en `config`; `cost_usd` incluye el embedding de la pregunta y la llamada al LLM.

## 6. Recuperación

1. **Análisis de la consulta:** se extraen identificadores probables (`ValidarUsuario`, `Pedidos`) y nombres de archivo. Si hay coincidencia exacta de nombre, esa unidad entra directo.
2. **Vectorial:** top 40 por distancia coseno.
3. **Léxica:** top 40 por `ts_rank` sobre `search_tsv`, más similitud de trigramas sobre `name`.
4. **Fusión RRF:** `score = Σ 1 / (60 + rank_i)`. Es simple, no necesita normalizar scores y está probada.
5. **Reranking:** cross-encoder sobre los top 30 fusionados → top 8. El proveedor va detrás de una interfaz (API de reranking o modelo local), elegido en la etapa 5 según costo y latencia medidos.
6. **Expansión por grafo:** para los top 8, se suman callers/callees e includes a 1 salto, con un presupuesto de tokens. Se mide si mejora preguntas del tipo "qué se rompe si cambio X".

Cada etapa es configurable por flag, para poder correr la matriz de evaluación.

**Línea base (etapa 2):** solo el paso 2, con k = 8 fragmentos por defecto, sobre unidades (config B) o ventanas fijas (config A), elegido con `strategy` en `POST /ask`. Las citas de la respuesta se verifican por código desde la etapa 3 (ver §7).

## 7. Generación

- El prompt incluye los fragmentos numerados con `archivo:línea-línea` y exige citar en formato `[archivo:inicio-fin]`.
- **Presupuesto de tokens (desde la etapa 2):** cada cliente de LLM declara su contexto y lo que reserva para la respuesta. El prompt (system incluido) puede usar el 90% de lo que queda; los fragmentos entran por orden de relevancia y se corta en el primero que no entra, sin promover uno menos relevante más chico. Los tokens se estiman con 3 caracteres por token (medido con `qwen2.5-coder` sobre los repos de ejemplo: entre 2,9 y 3,7). Lo que queda afuera se registra (`chunks_dropped` en la respuesta, `in_prompt` por fragmento en `query_logs`). Motivo: Ollama recorta en silencio los prompts más largos que su contexto, sacando texto del medio sin importar la relevancia; con Claude el tope (32k) es un límite de costo, no del modelo.
- **Verificación de citas (desde la etapa 3):** después de generar, se comprueba con código cada cita contra el índice y contra los fragmentos enviados al modelo. `/ask` devuelve el resultado junto a la respuesta, sin cambiarla ni rechazarla (eso es de la etapa 7). Cada cita lleva un `status`:
  - `verified`: todas las líneas citadas se le enviaron al modelo, en uno o más fragmentos.
  - `not_in_context`: el archivo y las líneas existen, pero no se enviaron completas.
  - `invalid`: la ruta no existe o es ambigua, las líneas no existen en el archivo, o no se envió ningún fragmento con ese número.
  - `cited_by` dice cómo citó el modelo: `path` es el formato pedido (`[archivo:inicio-fin]`) y `fragment_number` es la posición del fragmento en el prompt (`[1]`, `[1, 3]`, `[2-5]`, una cita por fragmento). En el segundo caso se completan la ruta y las líneas con las del fragmento. Si el modelo agrega líneas (`[1:576-598]`), se conservan las suyas y se verifican como cualquier otra. Un número pegado a un nombre (`rs[0]`) es código, no una cita.
  - Una cita por número sin líneas es `verified` siempre que el fragmento exista: dice menos que una por ruta, que además puede equivocarse en el archivo o en las líneas. Por eso las métricas separan los dos formatos (§8.4).
  - Una ruta acortada que coincide con un solo archivo del índice se completa y se marca `normalized: true`. Es un campo aparte del estado porque una cita puede estar acortada y, además, verificada o fuera de contexto. Se comparan carpetas completas, sin distinguir mayúsculas ni `\` de `/`; una coincidencia exacta tiene prioridad.
  - Una cita sin líneas (`[archivo.asp]`) solo afirma el archivo: es `verified` si se envió cualquier fragmento suyo. Las líneas quedan en `null`, lo que muestra que es menos precisa.
  - Un `file_summary` abarca todo el archivo pero solo contiene una descripción: no verifica citas a líneas de código, salvo la de su propio encabezado.
  - `no_citations: true` si la respuesta no cita nada.
  - `verified` dice que el modelo recibió esas líneas, no que respalden lo que afirma: eso lo mide el juez (§8.2).
- Si la recuperación no trae nada relevante (score del reranker bajo un umbral), la respuesta dice "no encontré evidencia en el código" en vez de inventar.

### Modernización (`POST /modernize`)
Entrada: id de unidad. Se arma el contexto con la unidad, sus dependencias directas y las tablas que toca. Salida:
- Código Python propuesto (función pura o endpoint FastAPI, según el caso).
- Esqueleto de tests pytest.
- Lista de **supuestos y riesgos** (tipos implícitos de VBScript, `On Error Resume Next`, manejo de `Null`/`Empty`, fechas y locale).

Se aclara en la UI que es una propuesta sin verificar.

## 8. Evaluación

Es lo que vuelve el proyecto creíble. **Se arma la línea base antes de optimizar.**

### 8.1 Dataset dorado
- 50 a 60 preguntas **escritas a mano** sobre el repo de ejemplo, en cuatro categorías: localizar ("¿dónde...?"), explicar ("¿qué hace...?"), impacto ("¿qué se rompe si...?") y datos ("¿qué toca la tabla X?").
- Cada pregunta guarda: unidades relevantes (ids estables: `archivo#nombre`), respuesta de referencia corta y categoría.
- Formato JSONL, versionado en git, en dos archivos:
  - `eval/golden.jsonl` (28 preguntas, 7 por categoría): el set de desarrollo. Es el único con el que se ajusta el sistema y se miran resultados por pregunta.
  - `eval/heldout.jsonl` (24 preguntas, 6 por categoría): el set de test. Se revisa a mano como el otro, pero no se corre hasta el final, para que el número publicado no salga optimista por haber ajustado el sistema mirando esas preguntas. `run` se niega a usarlo sin `--final`, que guarda los resultados aparte en `eval/results/final/`. Es una protección contra errores, no contra quien la saltee a propósito.
- Con 7 preguntas por categoría en desarrollo, una sola pregunta mueve el promedio de su categoría en unos 0,14: sirve para ver tendencias grandes, no diferencias chicas.
- El LLM puede sugerir candidatas, pero se revisan y corrigen todas a mano. Si no, se evalúa al modelo contra sí mismo.

### 8.2 Métricas
| Capa | Métrica |
|---|---|
| Recuperación | Recall@5, Recall@5 normalizado, hit rate@5, Recall@10, MRR, nDCG@10 |
| Generación | Fidelidad (¿todo lo afirmado está en el contexto?) y corrección vs. referencia, con LLM como juez |
| Citas | % de citas válidas (verificación por código) |
| Operación | Latencia p50/p95 por etapa, costo promedio por consulta |

**Qué cuenta como acierto en la recuperación:** las ventanas no tienen nombre de unidad, así que A y B se comparan por líneas con la misma regla. Un fragmento cubre una unidad relevante si se superponen en al menos la mitad del más corto de los dos; rozar una o dos líneas no alcanza. Los `file_summary` abarcan todo el archivo pero solo contienen una descripción: cuentan únicamente si la unidad relevante es el archivo mismo; de lo contrario, inflarían a B. Una unidad partida cuenta una sola vez, en su mejor posición. Los vectores de las preguntas se guardan en `embedding_cache` con clave propia, porque el proveedor embebe distinto una consulta y un documento.

**Por qué tres variantes del top 5:** Recall@5 divide los relevantes encontrados por todos los relevantes, así que una pregunta con 11 unidades no puede pasar de 5/11 aunque la búsqueda sea perfecta. El Recall@5 normalizado divide por `min(5, relevantes)` y no tiene ese techo; con 5 relevantes o menos coincide con Recall@5. El hit rate@5 vale 1 si aparece al menos un relevante en el top 5: dice si el modelo tiene por dónde empezar, no si tiene todo.

**Validación del juez:** se etiquetan a mano 28 respuestas, que son todas las de la config B en el set de desarrollo (§8.4), sin ver antes el puntaje del juez (Gemini, ver §12). El README reporta el acuerdo juez-humano **junto con el tamaño de la muestra (n = 28)** y su intervalo de confianza, porque con 28 casos el margen es amplio. Si el acuerdo es bajo, se ajusta el prompt del juez; en ese caso se informa también el acuerdo inicial, ya que el nuevo se mide sobre las mismas etiquetas que guiaron el ajuste.

Con cada puntaje se guarda el modelo que informa la API: Google puede redirigir un modelo retirado a otro más nuevo, y eso cambiaría el juez sin aviso.

**Opcional (v2):** comparar contra un juez abierto corrido en Colab sobre las mismas 28 etiquetas.

### 8.3 Matriz de comparación (resultado principal del README)
| Configuración | Fragmentado | Recuperación |
|---|---|---|
| A (línea base) | Ventanas fijas de ~800 tokens | Solo vectorial |
| B | Por unidad de código | Solo vectorial |
| C | Por unidad | Híbrida (RRF) |
| D | Por unidad | Híbrida + rerank |
| E | Por unidad + resumen contextual | Híbrida + rerank |
| F | Por unidad + resumen contextual | Híbrida + rerank + grafo |

Comando: `python -m legacylens.eval run --config <X>`. Genera `eval/results/<fecha>_<config>.json` y la tabla markdown para el README. Los números se publican como salgan, incluso si alguna técnica no mejora. Eso también es un hallazgo.

### 8.4 Respuestas guardadas
Las respuestas se generan una sola vez y se guardan; el juez y las etiquetas humanas puntúan ese mismo archivo. Comando: `python -m legacylens.eval answer --config <X>`, que escribe `eval/answers/<fecha>_<config>.json`.

- **Aparte de `run`:** medir la recuperación tarda segundos y generar puede tardar horas. Así, generar respuestas no reescribe los resultados de recuperación.
- **Mismo camino que `/ask`** (misma función, mismo `k` por defecto): se mide lo que recibe un usuario. Las métricas de recuperación, en cambio, miran los primeros 10.
- **Solo el set de desarrollo y el modelo local:** el comando no tiene opción para leer otro archivo de preguntas, y se niega a correr con un proveedor pago.
- **El encabezado** guarda la config, el modelo, los límites de tokens y el commit del código. Por eso no corre con cambios sin commitear en `src/`, y ese commit no se reescribe después.
- **Se guarda después de cada respuesta:** si se corta, el mismo comando sigue donde quedó, solo con la misma configuración. Un archivo completo no se regenera.
- **Los fragmentos se guardan por ubicación y hash, no con su contenido:** el código es de los repos de ejemplo, con su propia licencia. El juez lo lee del índice y tiene que verificar el hash.
- **Métricas por respuesta:** % que cita en el formato pedido (al menos una cita por ruta), % que cita solo por número de fragmento y % sin citas. Suman 100%.
- **Métricas por cita, aparte:** % en cada estado (§7), sin importar el formato. Va siempre con las anteriores: un modelo que casi no cita podría tener 100% de citas válidas. También se informa la latencia p50/p95.
- **Volver a verificar sin regenerar:** si cambia el verificador, `python -m legacylens.eval verify <archivo>` recalcula las citas a partir del texto y los fragmentos guardados. No cambia el texto ni el resto del archivo, y guarda en `citations_commit` el commit del código que verificó; `code_commit` sigue siendo el que generó las respuestas.

## 9. API (borrador)

| Método | Ruta | Qué hace |
|---|---|---|
| `POST` | `/repos` | Registra e indexa un repo (tarea en background) |
| `GET` | `/repos/{id}` | Estado de la indexación y estadísticas |
| `POST` | `/ask` | Pregunta → respuesta, citas, fragmentos, tiempos, costo |
| `GET` | `/units/{id}` | Código y metadatos de una unidad |
| `GET` | `/units/{id}/graph` | Dependencias entrantes y salientes |
| `POST` | `/modernize` | Propuesta de migración de una unidad |
| `GET` | `/health` | Salud del servicio y la base |

## 10. Stack

- Python 3.14, FastAPI, Pydantic v2, pydantic-settings
- SQLAlchemy 2.0 + psycopg 3, `pgvector` (paquete Python), Alembic
- PostgreSQL 16 con pgvector y pg_trgm (imagen `pgvector/pgvector`)
- Proveedores de LLM, embeddings y reranking detrás de interfaces propias (`LLMClient`, `Embedder`, `Reranker`), configurables por variables de entorno. Elegidos en la etapa 2: Voyage `voyage-code-3` y un modelo local (`qwen2.5-coder:7b` con Ollama), con Claude Haiku 5.5 como alternativa paga (ver §12)
- pytest, ruff, GitHub Actions (lint + tests en cada push)
- Gestor de dependencias: `uv` (o pip + venv si complica)
- UI: React + Vite (JavaScript)
- docker-compose: `db` desde la etapa 0. La API corre local con `uvicorn` hasta que haga falta contenerizarla (a más tardar en la etapa 9, junto con `ui`). Así se introduce Docker de a un concepto por vez.
- Acceso a la base **síncrono** (SQLAlchemy 2.0 + psycopg 3). FastAPI corre los endpoints síncronos en un threadpool y el cuello de botella es el LLM, no la base. Se pasa a async solo si una medición lo justifica.
- El repo de ejemplo no se commitea: se descarga con un script a una carpeta ignorada por git, fijando el commit exacto para que sea reproducible.

**¿Por qué no LangChain?** La recuperación está escrita a mano a propósito: cada etapa (fusión, reranking, verificación de citas) queda explícita, se puede medir por separado y cambiar sin pelear con abstracciones. Con LangChain se puede hacer, pero las piezas clave quedarían escondidas.

## 11. Repo de ejemplo

Criterios para elegir (etapa 0):
- Código **open source con licencia que permita uso** (MIT, BSD, GPL, etc.), revisada.
- Entre 100 y 500 archivos, con ASP clásico y, si se puede, un segundo repo VB6.
- Que tenga lógica de negocio real (carrito, foro, CMS, gestión) y SQL embebido.
- Nada de código propietario.

En el README se cita el repo usado, con su licencia y un enlace.

### Elegidos (etapa 0)
Se descargan con `uv run python scripts/fetch_sample_repos.py` a `sample-repos/` (ignorado por git), fijados a un commit exacto.

| Repo | Licencia | Commit | Contenido |
|---|---|---|---|
| [gavincox/snitz-speedball-pro](https://github.com/gavincox/snitz-speedball-pro) (Snitz Forums 2000 v3.4.07) | GPL-2.0 | `0a014024a01a` | 107 `.asp`, ~38k líneas, `#include` en 77 archivos, ~244 `Sub`/`Function`, ~290 sentencias SQL (lectura y escritura) |
| [xxdoc/vb6-inventory-parfum](https://github.com/xxdoc/vb6-inventory-parfum) | GPL-2.0 | `24d368d8b929` | VB6 + MySQL: 14 `.frm`, 2 `.bas`, 1 `.vbp`, ~11k líneas, ~251 procedimientos, SQL casi todo de lectura |

Notas para la etapa 1:
- Snitz fue elegido por ser una app real y conocida de la época, con mucho SQL embebido e includes encadenados: ejercita el grafo de dependencias.
- El repo VB6 trae diseñadores `.dsr` (DataEnvironment / DataReport), que no están en la lista de extensiones soportadas. Se decide en la etapa 1 si se parsean o se ignoran.
- Ambos tienen connection strings con credenciales: sirven de casos reales para los tests de enmascarado (§4.4).
- Al usar código GPL solo como datos de entrada (no se redistribuye ni se enlaza), la licencia MIT de LegacyLens no se ve afectada.

## 12. Riesgos y decisiones abiertas

| Tema | Riesgo | Mitigación |
|---|---|---|
| Parser heurístico | Llamadas mal resueltas | Confianza por edge, tests con fixtures, documentarlo |
| Costo de resúmenes contextuales | Una llamada LLM por unidad | Cache por hash, modelo barato, medir si vale la pena (config E vs. D) |
| Juez LLM sesgado | Métricas infladas | Validación contra 28 etiquetas humanas, con el acuerdo y el tamaño de muestra en el README |
| Demo pública | Gasto de API | Rate limit por IP, tope diario, o solo video |
| Docker en Windows | Necesita virtualización activa (WSL2) | Verificar en la etapa 0 |

Decisiones abiertas: reranker (API o local) y si la demo es en vivo o solo video.

### Proveedores (etapa 2)
| Uso | Proveedor y modelo | Por qué | Descartado |
|---|---|---|---|
| Embeddings | Voyage AI `voyage-code-3`, 1024 dimensiones, por HTTP con `httpx2` | Entrenado para código; el tier gratuito cubre de sobra este repo | OpenAI `text-embedding-3-small` (genérico, otra cuenta); modelo local con sentence-transformers (trae torch, lento en CPU); el SDK `voyageai` (numpy, aiohttp y tokenizers para un solo POST) |
| Respuestas (`/ask`) y resúmenes (por defecto) | Modelo local `qwen2.5-coder:7b` (Q4, ~4,7 GB) servido por Ollama, por su API compatible con OpenAI y `httpx2` | Costo cero y sin límites por minuto: la evaluación se puede repetir cuantas veces haga falta. Específico para código y entra en una GPU de 6 GB con 8k de contexto | Claude Haiku 5.5 (exige cargar créditos; queda implementado como alternativa); Gemini gratuito (límites por minuto/día, datos usados por Google); ChatGPT Free (no tiene API); SDK de Ollama (dependencia extra y ata el cliente a un solo servidor) |
| Respuestas (alternativa paga) | Claude Haiku 5.5 (`claude-haiku-5-5`), effort `low`, SDK oficial `anthropic`, con `LEGACYLENS_LLM_PROVIDER=anthropic` | Mejor calidad por centavos, para comparar contra el modelo local | Sonnet/Opus para responder (más caros sin necesidad para la línea base) |
| Juez de la evaluación (etapa 3) | Gemini, en un modelo del tier gratuito (el modelo exacto se fija al implementarlo) | Más fuerte que el modelo que responde, de otra familia y sin costo. Los límites del tier gratuito molestan menos en un proceso por lotes. Google puede usar el contenido enviado, pero el código de ejemplo es público | Un 7B local (poco confiable como juez). Un modelo abierto en Colab: más reproducible, pero con pasos manuales y GPU no garantizada; queda como comparación opcional para la v2 |

**Servidor local:** Ollama (CLI, queda corriendo como servicio, `ollama pull` reproducible, imagen Docker para un deploy futuro). LM Studio sirve la misma API en `http://localhost:1234/v1`, así que funciona sin cambios de código; se descartó como opción por defecto porque se configura desde una interfaz gráfica, menos reproducible desde el README. El largo de contexto se fija en el servidor (`OLLAMA_CONTEXT_LENGTH=8192`): Ollama recorta en silencio los prompts más largos. `temperature=0` para respuestas reproducibles.

- Modelos, effort y precios por millón de tokens se configuran por variables de entorno; el costo de cada consulta se calcula con el `usage` que devuelve cada API.
- Sin medio de pago, Voyage limita a 3 requests y 10K tokens por minuto. El cliente regula el ritmo de su lado (configurable, con esos valores por defecto): cada lote usa como mucho el 80% del presupuesto de tokens por minuto, y el siguiente request espera según los tokens que informó la API. La primera ingesta completa de los repos de ejemplo (~1,4M tokens) tarda unas 2,5 horas, una sola vez; después todo sale de la cache. Se descartó cargar un medio de pago para no depender de una tarjeta registrada.
- La dimensión (1024) queda fija en la migración 0003. Cambiar de modelo de embeddings con otra dimensión exige una migración nueva; con la misma dimensión, alcanza con reembeber (la cache es por modelo).
