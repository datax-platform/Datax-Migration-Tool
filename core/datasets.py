"""Guarda el producto final (vista de prueba) en DATA_DB_<PAIS>, esquema 'datasets'.

Solo escribe en ese esquema, que debe existir. Cada tabla creada aquí lleva un comentario; una tabla sin ese
comentario es de otra persona y nunca se reemplaza. La migración no se toca.
"""
import io
import re
from datetime import datetime
from typing import Any, Dict, List

import pandas as pd

SCHEMA = "datasets"
MARK = "DATAX Migration Tool"


class TableExists(Exception):
    """Ya existe y la creó la herramienta: hay que confirmar el reemplazo."""


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def clean_name(name: str) -> str:
    n = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{1,60}", n):
        raise ValueError("Nombre de tabla inválido: usa letras, números y guion bajo (máximo 60).")
    return n


def column_types(df: pd.DataFrame) -> List[str]:
    """Tipo real según TODOS los valores; ante la duda, texto."""
    out = []
    for c in df.columns:
        v = df[c].dropna().astype(str).str.strip()
        v = v[v != ""]
        # Mes y Día se publican como '01': siempre texto, para que el tipo no dependa del mes que se guarde
        if v.empty or str(c).strip().lower() in ("mes", "día", "dia"):
            out.append("text")
        elif v.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all():
            out.append("date")
        elif v.str.fullmatch(r"-?(0|[1-9]\d{0,8})").all():
            out.append("integer")
        elif v.str.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?").all() and not v.str.match(r"-?0\d").any():
            out.append("numeric")
        else:
            out.append("text")
    return out


def list_datasets(engine) -> List[Dict[str, Any]]:
    from sqlalchemy import text
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT c.relname, obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :s AND c.relkind IN ('r', 'p') ORDER BY 1"), {"s": SCHEMA}).fetchall()
    return [{"name": r[0], "comment": r[1] or "", "ours": (r[1] or "").startswith(MARK)} for r in rows]


def save_dataset(df: pd.DataFrame, name: str, engine, source: str = "", overwrite: bool = False) -> Dict[str, Any]:
    """Crea (o reemplaza, si overwrite) datasets.<name>. Todo en una transacción: si algo falla, no cambia nada."""
    from sqlalchemy import text
    name = clean_name(name)
    if df is None or df.empty:
        raise ValueError("El producto no tiene filas: no se guarda nada.")
    cols = [str(c) for c in df.columns]
    if len(set(cols)) != len(cols):
        raise ValueError("Hay columnas con el mismo nombre.")
    long = [c for c in cols if len(c.encode("utf-8")) > 63]
    if long:
        raise ValueError(f"PostgreSQL admite 63 caracteres por columna: {', '.join(long)}")
    types = column_types(df)
    full = f"{_q(SCHEMA)}.{_q(name)}"
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False)
    buf.seek(0)
    comment = f"{MARK} · prueba · {source} · {datetime.now().isoformat(timespec='seconds')}"
    with engine.begin() as conn:
        if not conn.execute(text("SELECT 1 FROM pg_namespace WHERE nspname = :s"), {"s": SCHEMA}).first():
            raise ValueError(f"No existe el esquema '{SCHEMA}' en la base.")
        row = conn.execute(text(
            "SELECT obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :s AND c.relname = :t"), {"s": SCHEMA, "t": name}).first()
        if row is not None:
            if not (row[0] or "").startswith(MARK):
                raise ValueError(f"{SCHEMA}.{name} ya existe y no la creó esta herramienta: elige otro nombre.")
            if not overwrite:
                raise TableExists(f"{SCHEMA}.{name} ya existe ({row[0]}).")
            conn.execute(text(f"DROP TABLE {full}"))
        cur = conn.connection.cursor()
        cur.execute(f"CREATE TABLE {full} (" + ", ".join(f"{_q(c)} {t}" for c, t in zip(cols, types)) + ")")
        cur.copy_expert(f"COPY {full} FROM STDIN WITH (FORMAT csv)", buf)
        cur.execute(f"COMMENT ON TABLE {full} IS %s", (comment,))
        cur.execute(f"SELECT count(*) FROM {full}")
        n = cur.fetchone()[0]
        if n != len(df):
            raise RuntimeError(f"Se esperaban {len(df)} filas y entraron {n}: no se guardó nada.")
    return {"schema": SCHEMA, "table": name, "rows": int(n), "replaced": row is not None,
            "columns": [{"name": c, "type": t} for c, t in zip(cols, types)]}
