# LegacyLens — Plan de trabajo

Cada etapa termina con algo que funciona, tests en verde y un commit. **No se pasa a la siguiente sin cumplir el "listo cuando".**
Regla de oro: **medir antes de optimizar**. La evaluación (etapa 3) va antes que las mejoras (etapas 4 a 6).

---

## Etapa 0 — Preparación
- [x] Verificar que Docker Desktop funcione en Windows (requiere virtualización activa en BIOS/UEFI y WSL2). Probar `docker run hello-world`.
- [x] Elegir el repo de ejemplo según los criterios de DESIGN.md §11 y anotar su licencia. (Snitz Forums + vb6-inventory-parfum, ambos GPL-2.0)
- [x] Crear el repo en GitHub (privado hasta la etapa 9).
- [x] Esqueleto: `pyproject.toml`, estructura `src/legacylens/`, `tests/`, `.env.example`, `.gitignore`.
- [x] `docker-compose.yml` con Postgres 16 + pgvector. Alembic con la migración inicial (extensiones `vector` y `pg_trgm`).
- [x] FastAPI con `/health` que verifique la conexión a la base.
- [x] GitHub Actions: ruff + pytest.

**Listo cuando:** `docker compose up` levanta la base, `/health` responde OK y CI pasa.

## Etapa 1 — Parser e ingesta (sin IA)
- [x] Fixtures en `tests/fixtures/` con casos reales: Sub/Function anidados en ASP, `<% %>` mezclado con HTML, `#include`, SQL en strings, `.frm` con eventos y `.bas`.
- [x] Parser por máquina de estados → unidades con líneas exactas.
- [x] Extracción de edges: includes, calls, reads_table, writes_table.
- [x] Enmascarado de secretos, con tests.
- [x] CLI: `python -m legacylens.ingest <ruta>` guarda archivos, unidades y edges en la base (todavía sin embeddings).
- [x] Reindexado incremental por hash.

**Listo cuando:** se indexa el repo de ejemplo completo, hay tests de cada caso del parser y un reporte con la cantidad de unidades por tipo y de edges por tipo.

**Resultado (2026-12-06):** `python -m legacylens.ingest <ruta>` sobre los repos de ejemplo. `scripts/check_units.py` confirma que las 785 unidades de código coinciden con sus líneas originales.

| Repo | Archivos | file_summary | procedure | form_event | asp_block | calls | includes | reads_table | writes_table | Secretos |
|---|---|---|---|---|---|---|---|---|---|---|
| snitz-forums | 107 | 107 | 262 | – | 267 | 1165 | 310 | 286 | 195 | 9 |
| vb6-inventory-parfum | 17 | 17 | 93 | 163 | – | 467 | 15 | 36 | 3 | 3 |

Las unidades incluyen las partes de unidades grandes (72 unidades partidas). Los `writes_table` de VB6 son pocos porque ese repo escribe a través de una capa genérica (`updateData(tbl, ...)`); ver DESIGN.md §4.3.

## Etapa 2 — Embeddings y RAG mínimo (línea base)
- [x] Interfaces `Embedder` y `LLMClient` con un proveedor concreto cada una (Voyage `voyage-code-3`; modelo local con Ollama por defecto y Claude Haiku 5.5 como alternativa; ver DESIGN.md §12).
- [x] Embeddings de unidades, con cache por hash.
- [x] Búsqueda vectorial y `POST /ask` v0: top-k vectorial → LLM → respuesta con citas.
- [x] Registro en `query_logs` de tiempos, tokens y costo.
- [x] Modo de fragmentado alternativo "ventanas fijas" (para la config A de la evaluación).
- [x] Prueba de punta a punta con los proveedores reales (necesita `VOYAGE_API_KEY` en `.env` y Ollama con `qwen2.5-coder:7b`).
- [x] Presupuesto de tokens para el contexto: el prompt no puede pasar el contexto del modelo local (ver resultado y DESIGN.md §7).

**Listo cuando:** se puede preguntar por API y la respuesta trae citas, tiempos y costo.

**Resultado (2026-12-07):** tres preguntas reales a `POST /ask` (estrategia `units`, k=8) con Voyage `voyage-code-3` y `qwen2.5-coder:7b` en Ollama (GTX 1660 Ti de 6 GB, contexto 8192).

| Pregunta | Fragmento correcto | Citas | Tokens entrada / salida | Generación |
|---|---|---|---|---|
| Cómo se valida usuario y contraseña al loguearse (Snitz) | `chkUser` en `inc_func_common.asp`, 1.º | 1, dentro del contexto | 8.092 / 143 (**recortado** por Ollama) | 219 s |
| Qué tablas se escriben al publicar un tema (Snitz) | `post_info.asp`, 2.º | 1, dentro del contexto | 2.947 / 83 | 74 s |
| Cómo se guarda un perfume nuevo (VB6) | `cmdSave_Click` de `FrmParfum.frm`, 1.º y 2.º | **0**: la respuesta es correcta pero no usa el formato de cita | 7.538 / 357 | 220 s |

- Embeddings: 1.742 textos (909 unidades, 833 ventanas), ~1,4M tokens, con el límite gratuito de Voyage. Embeber la pregunta tarda ~0,7 s; la búsqueda vectorial, 30–80 ms.
- Costo: 0 USD (el LLM es local; el embedding de la pregunta figura a precio de lista, ~0,000003 USD).
- Problemas encontrados: (1) con k=8 y unidades de hasta 1.500 tokens el prompt puede pasar los 8.192 tokens y Ollama lo recorta sin avisar (lo confirma su log, `truncated = 1`); (2) el modelo de 7B no siempre cita con el formato pedido; (3) la generación tarda de 1 a 4 minutos, porque el modelo no entra entero en la GPU. El (1) se resuelve con el presupuesto de tokens; el (2) se mide en la etapa 3 (verificación de citas) y se ataca en la etapa 7.

## Etapa 3 — Evaluación (la más importante)
- [x] Escribir **a mano** 50–60 preguntas (4 categorías, ver DESIGN.md §8.1). (52: 28 en `eval/golden.jsonl` para ajustar y 24 en `eval/heldout.jsonl`, que se corren una sola vez al final)
- [x] Métricas de recuperación: Recall@5/10, Recall@5 normalizado, hit rate@5, MRR, nDCG@10. (regla de aciertos en DESIGN.md §8.2)
- [ ] Juez LLM (Gemini) de fidelidad y corrección, validado contra 28 respuestas etiquetadas a mano: todas las de la config B en el set de desarrollo.
- [ ] Reportar en el README el acuerdo juez-humano con su tamaño de muestra (n = 28, todas las respuestas de B en el set de desarrollo).
- [x] Verificación de citas por código. (estados y reglas en DESIGN.md §7; el % de citas válidas se suma a `eval run` junto con la generación)
- [ ] Comando `python -m legacylens.eval run --config A B` → JSON + tabla markdown. (recuperación lista, con `find` y `validate` para escribir las preguntas; respuestas con `eval answer`, en `eval/answers/`, DESIGN.md §8.4; falta el juez)
- [ ] Correr las configs A y B y guardar los resultados.

**Listo cuando:** hay una tabla con A vs. B y se puede reproducir con un comando.

## Etapa 4 — Búsqueda híbrida
- [ ] Búsqueda léxica (tsvector `simple` + trigramas sobre nombres) y `search_text` con identificadores separados.
- [ ] Análisis de la consulta: coincidencia exacta de identificadores.
- [ ] Fusión RRF.
- [ ] Correr la config C.

**Listo cuando:** la tabla tiene la fila C y hay una nota de qué categorías de preguntas mejoraron.

## Etapa 5 — Reranking
- [ ] Interfaz `Reranker`. Probar dos opciones (API y/o modelo local) y elegir según calidad, latencia y costo medidos.
- [ ] Correr la config D.

## Etapa 6 — Contexto: resúmenes y grafo
- [ ] Resúmenes contextuales por unidad (cacheados). Correr la config E.
- [ ] Expansión por grafo a 1 salto con presupuesto de tokens. Correr la config F, mirando en especial las preguntas de "impacto".

**Listo cuando:** la matriz A–F está completa, con conclusiones honestas.

## Etapa 7 — Generación robusta
- [ ] Prompt final con citas obligatorias y verificación posterior.
- [ ] Umbral de "no encontré evidencia".
- [ ] Endpoints `/units/{id}` y `/units/{id}/graph`.

## Etapa 8 — Modernización
- [ ] `POST /modernize`: código Python + tests pytest esqueleto + supuestos y riesgos.
- [ ] 5 ejemplos curados en `examples/modernize/` para el README.

## Etapa 9 — Demo y publicación
- [ ] UI React + Vite: pregunta, respuesta con citas clicables, visor de código con líneas resaltadas, panel de tiempos y costo, botón "Modernizar".
- [ ] Diagrama de arquitectura (Mermaid en el README).
- [ ] Video o GIF de 1–2 minutos al principio del README.
- [ ] README final en inglés (ver estructura en README.md). Traducir `docs/DESIGN.md` al inglés.
- [ ] Revisar que no haya secretos ni código propietario en el historial de git.
- [x] Limpiar del historial de git las versiones viejas de CLAUDE.md con contenido personal antes de hacer público el repo. (hecho con git filter-repo; el repo de GitHub se recreó para purgar los commits viejos)
- [ ] Hacer público el repo y fijarlo en el perfil de GitHub.

## Etapa 10 (opcional) — Demo en vivo
- [ ] Deploy de la API + base gestionada con pgvector, con límite de uso por IP y tope diario de gasto.

## v2 (opcional)
- [ ] Comparar a Gemini con un juez abierto corrido en Colab, sobre las mismas 28 etiquetas.
