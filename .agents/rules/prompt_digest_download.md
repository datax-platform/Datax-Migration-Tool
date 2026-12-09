<!--
Resumen de reglas que se envía a la IA al generar robots de DESCARGA.
Condensa la skill crear-robot-descarga, la sección 2 de datax_standards.md y GUIA_ROBOTS_DESCARGA.md.
Cada bloque "section" de tipo se envía solo para ese tipo (ver core/agent_generator.py).
Si cambias una regla en esos documentos, actualízala también aquí.
-->

<!-- section: core -->
## Reglas DATAX para robots de descarga

**Clase**
- Nombre de clase = código del robot (`class D_BO_000000289(Download_Base)`) y alias final `Robot = D_BO_000000289`.
- Imports directos, sin `try/except`:
  `from models.download.Download_Base import Download_Base`
  `from models.download.tools.download_tools import format_date, month_to_number, month_abr_to_number, last_day_month, createDirectoryStruct, remove_tmp, text_extract`

**Reglas transversales**
- Recrear `tmp` desde cero antes de guardar: `shutil.rmtree(tmp_dir)` si existe y `os.makedirs(tmp_dir, exist_ok=True)`, con `tmp_dir = os.path.join(path, "tmp")`.
- Devolver solo archivos con fecha ESTRICTAMENTE mayor a `updated_to` (`file_date > updated_to`).
- Playwright: `chromium.launch(headless=True)`, User-Agent de escritorio moderno y `try...finally` con `browser.close()`.
- Fecha interna: Excel con `openpyxl` (`read_only=True`) o `pd.read_excel` sobre las primeras 10-15 filas; PDF con `text_extract`; meses en español con `month_to_number`.
- Diccionarios de salida con llaves exactas `tmp_path`, `updated_to` (`YYYY-MM-DD`) y `download_url`.
- Nunca quemar fechas ni URLs de archivos concretos: descubrirlas navegando desde `main_url`.
- Si el portal publica `.zip`, extraer el Excel/PDF con `zipfile` dentro de `tmp` y trabajar con ese archivo.
- Helpers: `format_date(date_str, format)` → datetime; `month_to_number('julio')` → 7; `text_extract(pdf_path)` → líneas del PDF; `createDirectoryStruct(file_date, base_path, freq)`.

<!-- section: tipo_i -->
## Tipo I: descarga asistida por la plataforma
- `get_file_url(self, main_url, updated_to, key_words="", format="%Y-%m-%d") -> list`: navega y devuelve la lista de URLs directas de archivos (strings). No descarga.
- `compare_files(self, files_paths, updated_to, format="%Y-%m-%d") -> list`: recibe `[{'download_url', 'tmp_path'}]` ya descargados por la plataforma, lee la fecha interna de cada archivo y devuelve `[{'tmp_path', 'updated_to', 'download_url'}]` con fecha > `updated_to` (o `[]`).

<!-- section: tipo_ii -->
## Tipo II: el robot descarga y luego compara
- `verify_download(self, main_url, updated_to, path, key_words="", format="%Y-%m-%d") -> list`: recrea `tmp`, descarga ahí (cookies, headers o sesión si hace falta) y devuelve `[{'tmp_path', 'download_url'}]`.
- `compare_files(self, files_paths, updated_to, format="%Y-%m-%d") -> list`: lee la fecha interna y devuelve `[{'tmp_path', 'updated_to', 'download_url'}]` con fecha > `updated_to`.

<!-- section: tipo_iii -->
## Tipo III: pipeline integrado (APIs, scraping complejo)
- `check_new_data(self, main_url, updated_to, path, key_words=None, format="%Y-%m-%d") -> list`: recrea `tmp`, consulta la API o portal, descarga o genera el archivo en `tmp`, valida fecha > `updated_to` y devuelve `[{'tmp_path', 'updated_to', 'download_url'}]` (o `[]`).

<!-- section: tipo_iv -->
## Tipo IV: descarga por lote con prefijo de fecha
- `get_data(self, main_url, path, updated_to, format="%Y-%m-%d") -> str`: recrea `tmp`, descarga los archivos nuevos y devuelve la ruta de `tmp` como string.
- Cada archivo debe empezar con la fecha ISO: `2026-07-31_resumen_operaciones.xlsx` (regex `^\d{4}-\d{2}-\d{2}`).
