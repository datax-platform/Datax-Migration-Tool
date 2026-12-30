<!--
Resumen de reglas que se envía a la IA al generar robots de CONVERSIÓN.
Condensa la skill crear-robot-conversion, datax_standards.md y GUIA_ROBOTS_CONVERSION.md
sin repetir. Cada bloque "section" se envía solo si aplica al reporte (ver core/agent_generator.py).
Si cambias una regla en esos documentos, actualízala también aquí.
-->

<!-- section: core -->
## Reglas DATAX para robots de conversión

**Clase**
- Nombre de clase = código del reporte (`class D_BO_000000130_01(Conversion_Base)`) y alias final `Robot = D_BO_000000130_01`.
- SOLO 2 métodos: `extraction()` y `validate_data_results()`. Sin `__init__` ni métodos `self._x()`. Las funciones de apoyo van anidadas dentro de `extraction()` o a nivel de módulo.
- Imports directos, sin `try/except`:
  `from models.conversion.Conversion_Base import Conversion_Base`
  `from models.conversion.tools.conversion_tools import to_numeric_datax`
- Código, variables y comentarios en inglés; PEP 8.

**extraction()**
- No envolver todo en `try/except` que devuelva `("", pd.DataFrame())`: oculta el error real. Deja que la excepción suba.
- PROHIBIDO hardcodear listas/diccionarios con nombres de cuentas o rubros. Ubicar la tabla con celdas pivote (palabras ancla, prefijos `(+)`, `(-)`, `(=)`, numeración de cuentas) y deducir la jerarquía por sangría (`alignment.indent` o espacios iniciales), negrita o numeración. Todo texto sale de la celda.
- No hardcodear coordenadas del ejemplo: usar el mapa de coordenadas de la muestra o detectarlas buscando la fila de encabezados.
- Máquina de estados: actualizar `current_nv1/nv2/nv3` ANTES de comprobar si la fila tiene números (`if not has_numbers: continue`), o se pierden las secciones cuyo título no tiene valores.
- Omitir filas basura como datos: notas, `FUENTE`, `ELABORACIÓN` (estas se guardan en `nota1..N`, ver abajo), encabezados repetidos, `Unnamed:`, y banners de subtotales cruzados (ej. `TOTAL DEPÓSITOS` que agrupa varias secciones).
- Excel con varias hojas: procesar solo la hoja de este reporte (por nombre o `page_number`).

**Fechas**
- Nunca quemar fechas (`return "2026-08-16"`). Sacarlas del título, de los encabezados o del nombre del archivo.
- Fechas mensuales = último día del mes (`calendar.monthrange`). Formato string `YYYY-MM-DD`.

**Títulos (`titles`)**
- Son SOLO los textos que el documento trae ENCIMA de la fila de encabezados de columnas, en orden de lectura (fila por fila, de izquierda a derecha; en PDF, línea por línea).
- Cada texto separado (celda o línea) es un título propio. No unas celdas distintas en un solo título; la única excepción es una misma frase partida en dos celdas (ej. `CUENTAS MONETARIAS DE ` + `NO BANCOS`).
- La unidad (ej. `(En miles de bolivianos)`) es siempre un título propio, aunque esté en otra columna de la misma fila. Búscala en todas las columnas de esas filas, no solo en la columna A.
- La fila de encabezados de columnas (departamentos, meses, monedas…) y las filas de sección o datos NO son títulos.
- Extrae los títulos recorriendo todas las columnas de las filas superiores hasta la fila de encabezados; no los escribas a mano en el código ni pongas títulos de respaldo inventados.
- Si la inspección trae "TÍTULOS DEL DOCUMENTO", tu `titles` debe dar exactamente esa lista.

**Notas al pie (`nota1..notaN`)**
- Son los textos que el documento trae DEBAJO de la tabla: `FUENTE`, `ELABORACIÓN`, `NOTAS`, aclaraciones (`(1) ...`, `p Información preliminar.`). Cada fila (Excel/CSV) o línea (PDF) es una nota propia, en orden de lectura.
- Van como columnas constantes `nota1..notaN` al INICIO de `df_melted` (antes de `nv1`). `insert_metadata` agrega luego `file` y `titulo1..N` delante, así que el orden final es `file, titulo1..N, nota1..N, nv1..nvN, fecha, valor`. `metadata_dict` NO cambia (sigue con 3 llaves).
- Formato: etiqueta + `": valor"` -> `"ETIQUETA: valor"` (`FUENTE` + `: Banco Central de Bolivia` -> `FUENTE: Banco Central de Bolivia`). La etiqueta `NOTAS`/`NOTA` se omite (`NOTAS` + `: p Información preliminar.` -> `p Información preliminar.`). Continuación `: texto` -> `texto`. Si la nota está en una sola celda, se deja tal cual.
- Extráelas recorriendo las filas debajo de la última fila de datos (todas las columnas); nunca las escribas a mano. Siguen sin ser filas de datos (no generan registros). Sin notas en el documento -> sin columnas `nota*`.
- Si la inspección trae "NOTAS DEL DOCUMENTO", tus columnas `nota1..N` deben dar exactamente esa lista. Patrón (Excel):
  ```python
  def read_footer_notes(ws, last_data_row):
      notes = []
      for r in range(last_data_row + 1, ws.max_row + 1):
          parts = [" ".join(str(ws.cell(r, c).value).split()) for c in range(1, ws.max_column + 1)
                   if ws.cell(r, c).value is not None and str(ws.cell(r, c).value).strip()]
          if not parts:
              continue
          label = None
          if len(parts) >= 2 and (parts[1].startswith(":") or parts[0].endswith(":")):
              label, parts = parts[0].rstrip(":").strip(), [parts[1].lstrip(":").strip()] + parts[2:]
          elif parts[0].startswith(":"):
              parts = [parts[0].lstrip(":").strip()] + parts[1:]
          value = " ".join(p for p in parts if p)
          if label and not re.match(r"^notas?$", label, re.I):
              value = f"{label}: {value}" if value else label
          if value and not re.match(r"^notas?:?$", value, re.I):
              notes.append(value)
      return notes

  notes = read_footer_notes(ws, last_data_row)
  for i, note in enumerate(reversed(notes)):
      df_melted.insert(0, f"nota{len(notes) - i}", note)
  ```

**Niveles nv1..nvN** (si Taiga trae Convert Image, su estructura manda)
- `nv1` raíz/total general (naranja), presente en todas las filas.
- `nv2` sector o agrupador mayor (celeste); `None` en la fila del total general.
- `nv3` entidad o subsector (verde). `nv4` instrumento o detalle (amarillo). `nv5`/`nv6` subdivisiones o dimensiones de columna.
- Niveles vacíos = `None`.

**validate_data_results()**
- Retorna `False` si todo cuadra y `True` si hay una discrepancia. Tolerancia `TOLERANCE = 6.0`.
- Recibe el DataFrame con `file`, `titulo1..N` y `nota1..N` agregadas: filtra columnas por nombre.
- Antes de validar, el test oficial pasa el DataFrame por `text_match`, que reemplaza los textos de los niveles según la tabla de reemplazos y puede cambiar mayúsculas (ej. `ME` -> `me`, `TOTAL SISTEMA` -> `Total Sistema`). Compara las etiquetas SIN distinguir mayúsculas (`.str.strip().str.upper()`) y no dependas del texto exacto de una etiqueta cuando puedas usar la estructura (ej. `nv3` vacío = fila de total general).
- Reportes aditivos: hijos suman al padre (detalle → subtotal → total de sección) y monedas suman al `TOTAL`, por cada fecha.
- Tasas, índices, porcentajes o variaciones: no sumar componentes; validar no vacío, numérico y sin NaN.
- No envolverla en `try/except` que oculte errores.

<!-- section: monedas -->
## Columnas de doble dimensión (agrupador + monedas)
- Si hay una fila agrupadora (ej. `C O N S O L I D A D O`) sobre otra de monedas (`MN`, `ME`, `MV`, `UFV`, `TOTAL`): `nv5` = agrupador, `nv6` = moneda.
- Validar por concepto y fecha: suma de monedas individuales = `TOTAL`.

<!-- section: multianual -->
## Series multi-anuales con acumulados y variaciones
- Años en la fila superior y meses en la inferior.
- Columnas mensuales: `nv5 = None`, `nv6 = None`, fecha fin de mes.
- `Cifras acumuladas a <mes> de cada gestión`: `nv5` = texto del acumulado, `nv6` = año (`'2025'`), fecha del corte de ese año.
- `Var % 26/25`: `nv5` = texto de la variación, `nv6 = None`, fecha del último corte.
- En la validación, sumar solo meses regulares (`df['nv5'].isna()`).

<!-- section: romanos -->
## Secciones con números romanos
- Si la columna A tiene solo el numeral (`VIII.`) y la B la descripción, `nv1 = f"{col_a} {col_b}"` (no mandar la descripción a `nv2`).
- Al cambiar de sección romana, reiniciar `current_nv2` y `current_nv3`.

<!-- section: resumen -->
## Tablas resumen al final de la hoja
- Si existe `RESUMEN DE OPERACIONES` (u otra tabla consolidada final) que repite nombres de secciones previas, detectar que se está dentro del resumen y no resetear `current_nv1` con esas filas.

<!-- section: matriz_pais -->
## Matrices país × fecha (remesas, comercio exterior)
- `nv1` = país (o el concepto general para la columna `TOTAL`, ej. `Remesas`). `nv2 = None` en meses regulares o `'2025p'` para cifras preliminares anuales.
- Preliminar del año en curso: fecha = mes máximo disponible en la hoja; año cerrado: `YYYY-12-31`.
- Ubicar encabezados buscando el primer país y el total; deduplicar por `["nv1", "nv2", "fecha"]` si se unen varias hojas.
- Validar por fecha y `nv2`: suma de países (incluido `Otros`) = total.

<!-- section: subastas_pdf -->
## Subastas de bonos y letras (PDF con pdfplumber)
- Niveles: `nv1` moneda, `nv2` serie, `nv3` plazo (`"{dias} días"`), `nv4` semana/año (`2026-39`), `nv5` emisor (`TGN`/`BCB`), `nv6` registro (`1..N` o `TOTAL`), `nv7` motivo de rechazo (`N`, `DPF`, `ED`, `DPM`, `TOTAL`), `nv8` métrica (`Monto Ofertado`, `Monto Demandado`, `T.R. %`, `T.D. %`, `T.E.A %`, `Monto Adjudicado`, `TRN %`).
- Bonos TGN suelen traer 1 tasa; letras BCB hasta 3: contar las tasas numéricas de la línea antes del monto adjudicado.
- Validar: suma de demandados y de adjudicados por registro = fila `TOTAL`; adjudicado total ≤ ofertado + tolerancia.

<!-- section: pdf -->
## Reportes en PDF
- Ubicar la página con las palabras clave (`key_words`) o `page_number`; extraer la tabla con `pdfplumber` o `extract_pdf_table_fitz`.
- Limpiar saltos de línea dentro de celdas y unir descripciones partidas en varias líneas antes de asignar niveles.
- **Títulos en PDF**: solo las líneas que están ENCIMA del borde superior de la tabla. La fila agrupadora (ej. ciudades), los encabezados de columnas, la fila de fechas y las filas de sección (ej. `HORTALIZAS`) están dentro de la tabla: NO son títulos. No cortes buscando una palabra del encabezado ni pongas títulos de respaldo. Usa este patrón:
  ```python
  tables = [t for t in page.find_tables() if len(t.rows) >= 3]
  table_obj = max(tables, key=lambda t: (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]))
  top = table_obj.bbox[1]
  titles = [" ".join(l["text"].split()) for l in page.extract_text_lines()
            if l["bottom"] <= top + 1.5 and l["text"].strip()]
  ```
- **Clave única por valor**: cada valor debe tener una combinación `nv1..nvN + fecha` única. Si la tabla trae otra serie junto al dato diario (variación %, acumulado, total), distínguela en un nivel (ej. `nvX = 'Variación %'`); nunca la dejes con la misma clave que el precio de esa fecha ni borres la columna de nivel que la identifica.
- **Mapear columnas por índice real**: leer las filas de encabezado de `extract_table()` y ubicar cada grupo, día y columna de variación por su posición; nunca suponer índices consecutivos. Las tablas pueden traer columnas que solo contienen símbolos (`↑`, `↓`, `=`): sáltalas, el valor está en la columna vecina.
- **Números**: quitar espacios entre dígitos dentro de cada celda (`'1 10.00'` → `'110.00'`), quitar `%` y convertir con el separador decimal QUE USA EL DOCUMENTO (la inspección lo indica), aunque `decimal_separator` de la plataforma diga otro. Marcas como `n.s.r.`, `s/d`, `-` o celdas vacías = sin dato: no generar fila.
- **Varias páginas con la misma tabla y otras entidades** (ciudades, bancos, regiones): procesar TODAS las páginas y tomar la entidad de la fila agrupadora de cada una. `page_number` devuelto = primera página procesada.
- **Columnas de variación o acumulado** junto a columnas diarias/mensuales: son otra serie, no otra fecha regular. Si Taiga define su nivel y fecha, síguelo; si no, usa como fecha el último día del período del encabezado.
