# Guía de Arquitectura: Capa de Producto (Producción) y Salida a Datax.Analyze

Este documento consolida el flujo oficial, las reglas técnicas y el mecanismo de publicación mediante el cual las tablas crudas migradas (`DATA_D_...`) se transforman en tablas de **Producto** (`database."DB_..."`) listas para consumirse en **Datax.Analyze.Console**.

---

## 1. Arquitectura General: De Tabla Migrada a Cubo en Analyze

El proceso de Producto toma las tablas aplanadas generadas por la etapa de Migración (`file`, `titulo1..4`, `nv1..nvN`, `fecha`, `valor`) y las transforma en tablas analíticas limpias bajo el esquema `database."<codigo_producto>"` (ej. `DB_BO_000014`, `DB_BO_000062`).

```mermaid
flowchart LR
    M["Tablas Migradas<br>(DATA_D_BO_...)"] --> P["Proceso Producto<br>(Python / DBT / Estrella)"]
    P --> DB["Tabla Destino<br>database.&quot;DB_BO_...&quot;"]
    DB --> CSV["post_load: Exportación CSV<br>(plus & free vía csv_sql)"]
    CSV --> AN["Datax.Analyze.Console<br>(Cubo / PivotTable)"]
```

### Registro Obligatorio en `platform_db`
Todo producto debe estar configurado en dos tablas de control en `platform_db`:
1. **`data_base`**: Define el código del producto (`db_code`), nombre (`name`), frecuencia (`data_frequency`) y la consulta SQL de exportación (`csv_sql`).
2. **`data_base_report`**: Relaciona cada producto (`db_code`) con los reportes migrados que lo alimentan (`report_code`).

---

## 2. Los 3 Tipos Oficiales de Producto

Según la documentación oficial (`creacion-dag-de-producto.pdf` y `documentacion-del-proceso-de-producto.pdf`), existen tres modalidades de implementación:

| Tipo | Cuándo se utiliza | Archivos requeridos | Flujo de nodos (Airflow) |
| :--- | :--- | :--- | :--- |
| **1. Producto Python** | Transformaciones con `pandas`: limpieza por regex, extracción de códigos/órdenes, conversión de moneda (`CurrencyExchange`). | `models/product/<PROD>/<PROD>.sql`<br>`models/product/<PROD>/<REP>.py` | `get_product_data` $\rightarrow$ `pre_load` (crea tabla y limpia rango `from_date..to_date`) $\rightarrow$ `load` (`get_load()` $\rightarrow$ `transform_report()` $\rightarrow$ `filter_table_columns()` $\rightarrow$ `load_to_database()` vía `MERGE`) $\rightarrow$ `post_load` |
| **2. Producto DBT** | Consolidación incremental 100% SQL (`UNION ALL` de múltiples reportes, agregaciones y filtros). | `dbt/product/models/schema.yml`<br>`dbt/product/models/marts/<PROD>.sql` | `get_product_data` $\rightarrow$ `load` (elimina registros `< from_date` y ejecuta modelo DBT `materialized='incremental'`) $\rightarrow$ `post_load` |
| **3. Producto Estrella** | Modelos relacionales complejos con tablas dimensionales (`dim_tiempo`, `dim_compania_seguro`, etc.). | `<REP>.py` (enriquece con `add_dim_cols` y genera `stg_<PROD>`)<br>`dbt/product/models/marts/<PROD>.sql` | `get_product_data` $\rightarrow$ `pre_load` (Python carga `stg_<PROD>`) $\rightarrow$ `load` (DBT cruza `stg_` con `dim_*`) $\rightarrow$ `post_load` |

### Implementación Base en Python (`Product_Base`)
En `models/product/Product_Base.py`, cada reporte hereda de `Product_Base` y define:
1. **`select`**: Diccionario que mapea el nombre de columna en `DATA_D_...` hacia el nombre analítico del producto.
2. **`transform_report(self, dataframe: pd.DataFrame)`**: Aplica limpieza, filtros, regex o cálculos sobre el DataFrame.

Ejemplo real (`models/product/DB_BO_000014/D_BO_000000447_55.py`):
```python
import pandas as pd
from models.product.tools.product_tools import CurrencyExchange
from models.product.Product_Base import Product_Base

class D_BO_000000447_55(Product_Base):
    select = {
        "nv1": "cuenta_nv1",
        "detalle": "cuenta_nv2",
        "nv2": "cia_seguro",
        "fecha": "tiempo",
        "valor": "monto_bs",
    }

    def transform_report(self, dataframe: pd.DataFrame):
        dataframe = dataframe.loc[~dataframe['cuenta_nv2'].str.contains(r'total', case=False, regex=True)]
        dataframe['orden_cuenta_nv2'] = dataframe['cuenta_nv2'].str.extract(r'\[(\d+)\]', expand=True).astype(int)
        dataframe['cuenta_nv2'] = dataframe['cuenta_nv2'].str.replace(r'\[\d+\]', '', regex=True).str.strip()

        min_date = dataframe['tiempo'].min()
        exchanger = CurrencyExchange(min_date=min_date)
        dataframe['monto_us'] = dataframe[['monto_bs', 'tiempo']].apply(
            lambda x: exchanger.get_currency_exchange(
                date=x['tiempo'], currency_from='BOB', currency_to='USD', value=x['monto_bs']
            ),
            axis=1,
        )
        return dataframe
```

---

## 3. Reglas Estrictas de Transformación y Limpieza

### 3.1. Columnas Obligatorias de Sistema (Esqueleto `.sql`)
Toda tabla destino de Producto Python (`models/product/<PROD>/<PROD>.sql`) debe contener estas 5 columnas de control junto a las columnas analíticas de negocio:
* `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
* `robot character varying(255)`
* *(Columnas analíticas de negocio: dimensiones `text`, `tiempo date`, hechos `numeric`)*
* `fecha_creacion date DEFAULT CURRENT_DATE`
* `fecha_modificacion timestamp DEFAULT CURRENT_TIMESTAMP` *(actualizado automáticamente por el trigger `actualizar_fecha_modificacion`)*
* `observations text`

> `filter_table_columns()` inspecciona las columnas físicas de la tabla destino y descarta automáticamente cualquier columna sobrante del DataFrame antes de insertar.

### 3.2. Estándar "Nueva Fábrica" vs "Vieja Fábrica"
1. **Glosas descriptivas en lugar de IDs**: En la nueva fábrica no existen identificadores numéricos opacos en las dimensiones; se almacenan directamente las glosas limpias y normalizadas.
2. **Un solo hecho cuando aplica**: Si una tabla tiene conceptos que representan operaciones distintas (ej. Producción vs. Siniestros), se unifican bajo una dimensión clasificadora (ej. `tipo_operacion`) y una única columna de hecho (`monto` / `valor`), salvo cuando se requieren dos monedas paralelas (`monto_bs` y `monto_us`).
3. **Limpieza de metadatos y ruido**:
   * Se descartan `file` y títulos estáticos (`titulo1..4`) que no aportan dimensión analítica.
   * Si el título indica escala (ej. `(En Miles de Bolivianos)`), se aplica el factor correspondiente o se deja explícito en el hecho.
   * Se filtran filas de totales/banners espurios (`Total`, `Tasas Máximas*`) para evitar doble conteo en los cubos.
   * Se limpian códigos incrustados entre corchetes (ej. `[101] Disponible` $\rightarrow$ `Disponible`), extrayendo el número a `orden_*` si se necesita preservar el orden contable.

### 3.3. Carga Incremental Idempotente (`MERGE`)
En `Product_Base.load_to_database()`:
* Se sube el DataFrame a una tabla temporal en `database."<uuid>"`.
* Se ejecuta un `MERGE INTO database."<codigo_producto>"` usando **todas las columnas no numéricas** (excepto `id`) como llave de cruce (`ON target.col = source.col`).
* Si la combinación de dimensiones + fecha ya existe, actualiza las medidas numéricas y concatena el nombre del robot; si no existe, inserta el registro nuevo.

---

## 4. Cómo se Logra que Salga Exactamente Como en `Datax.Analyze.Console`

El puente entre la tabla en PostgreSQL (`database."DB_..."`) y la vista tabular/cubo de **Datax.Analyze.Console** ocurre en el nodo **`post_load`** mediante `create_csv()` y `create_free_csv()` en `Product_Base.py`:

1. **Definición de `csv_sql` en `platform_db.data_base`**:
   * Es la consulta SQL que proyecta **únicamente las columnas que verá el usuario final** en Analyze.
   * Asigna los **nombres exactos de presentación** (aliases con mayúsculas/espacios si corresponde) y el orden de columnas.
   * Excluye columnas técnicas internas (`id`, `robot`, `fecha_creacion`, `fecha_modificacion`, `observations`).
   * Descompone la columna `tiempo` en niveles jerárquicos (`Año`, `Mes`, `Día`) ya sea mediante funciones de fecha SQL o haciendo `JOIN` con `dim_tiempo`.

2. **Generación de Archivos CSV (`plus` y `free`)**:
   * **`<codigo_producto>_plus.csv`**: Ejecuta `csv_sql` completo ordenado por `tiempo ASC` y exporta con delimitador `;` en UTF-8.
   * **`<codigo_producto>_free.csv`**: Agrega `WHERE tiempo <= '<free_date>'` (calculado automáticamente con `get_free_date` según frecuencia y rezago configurado) para limitar los datos gratuitos.

3. **Mapeo en `Datax.Analyze.Console`**:
   * Las columnas de texto y desglose temporal del CSV se mapean a las carpetas de **Dimensiones** en el *PivotTable Field List* (ej. *Tiempo* $\rightarrow$ `Año`, `Mes`, `Día`).
   * Las columnas numéricas se mapean a **Totals / Medidas** (ej. `Tasa %`, `Monto Bs`, `Puntos`, `Puesto`).
   * Las columnas auxiliares `orden_*` (extraídas en `transform_report`) permiten que cuentas contables o categorías en Analyze mantengan su orden jerárquico natural en lugar del orden alfabético.
