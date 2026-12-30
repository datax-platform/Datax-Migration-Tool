# 📘 Guía Completa de Desarrollo de Robots de Conversión

Bienvenido al equipo de ingeniería de datos de DATAX. Esta guía detalla cómo transformar archivos tabulares o reportes desestructurados (Excel y PDF) en el estándar oficial de datos de la plataforma.

---

## 1. ¿Qué es una Tabla "Melted" o Vertical?
En DATAX no almacenamos tablas con matrices de doble entrada. Toda tabla debe ser des-pivotada a formato vertical:

### Formato Original (Horizontal):
| Entidad | Caja de Ahorro | Plazo 30 días | Plazo 60 días |
|---|---|---|---|
| Banco A | 2.5% | 4.0% | 5.0% |

### Formato DATAX (Vertical / Melted):
| nv1 | nv2 | nv3 | fecha | valor |
|---|---|---|---|---|
| Tasas Activas | Banco A | Caja de Ahorro | 2026-09-06 | 2.5 |
| Tasas Activas | Banco A | Plazo 30 días | 2026-09-06 | 4.0 |
| Tasas Activas | Banco A | Plazo 60 días | 2026-09-06 | 5.0 |

---

## 2. Esquema Jerárquico de Niveles y Colores
- **`nv1` (Naranja)**: Concepto maestro / Total general que unifica el reporte.
- **`nv2` (Celeste)**: Sectores o agrupadores mayores.
- **`nv3` (Verde)**: Entidades o subsectores institucionales.
- **`nv4` (Amarillo)**: Instrumentos o tipos de valor individuales.
- **`nv5` (Sub-instrumento)**: Nivel de detalle específico cuando aplica.

---

## 2.1. Notas al pie (`nota1..notaN`)
Muchos documentos traen información debajo de la tabla (fuente, elaboración, notas). El robot la extrae como columnas constantes al inicio del DataFrame, de modo que tras `insert_metadata()` quedan después de los títulos y antes de `nv1`:

| … titulo1..N | nota1 | nota2 | nota3 | nota4 | nv1 | nv2 | nv3 | fecha | valor |
|---|---|---|---|---|---|---|---|---|---|
| … | FUENTE: Banco Central de Bolivia - Autoridad de Supervisión del Sistema Financiero | ELABORACIÓN: Banco Central de Bolivia - Asesoría de Política Económica | p Información preliminar. | CORRESPONDE A OBLIGACIONES CON EL SECTOR PRIVADO | BANCOS MÚLTIPLES | NACIONAL | MN | 2026-10-31 | 4959752.78404 |

- Cada fila (o línea en PDF) bajo la tabla = una nota, en orden.
- `FUENTE` + `: texto` → `FUENTE: texto`; la etiqueta `NOTAS` se omite; una continuación `: texto` → `texto`.
- Se extraen dinámicamente; si no hay notas, no hay columnas `nota*`. El validador de la herramienta compara `nota1..N` con las notas del documento.

---

## 3. Regla Estricta de la Clase Robot
La clase `Robot` debe tener **única y exclusivamente dos métodos**:
1. `extraction()`
2. `validate_data_results()`

❌ **Sin `__init__`**: Cualquier función de soporte se define anidada dentro de `extraction()`.

---

## 4. Reconciliación Matemática (`validate_data_results`)
La función debe comprobar por cada fecha de corte que:
$$\sum 	ext{Componentes (Amarillos)} = 	ext{Total General (Naranja)}$$
- Retorna `False` cuando los datos cuadran dentro de la tolerancia admitida (`TOLERANCE=6.0`).
- Retorna `True` si existe una discrepancia o error numérico.

---

## 5. Catálogo de Errores Comunes ("Gotchas")

### ❌ Gotcha 1: Fallback con fecha quemada
```python
# INCORRECTO:
except Exception:
    return "2026-08-16"  # ¡NUNCA! Rompe la detección de reportes nuevos en Airflow.

# CORRECTO:
m = re.search(r'(\d{4}-\d{2}-\d{2})', file_name)
if m:
    return m.group(1)
```

### ❌ Gotcha 2: Usar los imports locales de prueba
```python
# INCORRECTO (forma local, solo servía para pruebas de pasantes):
from conversion_tools import to_numeric_datax
try:
    from models.conversion import Conversion_Base
except ImportError:
    Conversion_Base = object

# CORRECTO (data-processing-platform):
from models.conversion.Conversion_Base import Conversion_Base
from models.conversion.tools.conversion_tools import to_numeric_datax
```
