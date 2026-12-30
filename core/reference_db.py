"""Base de referencia (SQLite o PostgreSQL): el PRODUCTO FINAL que debemos lograr.

La migración es la materia prima; con ella se arma el producto. La tabla de esta base es una MUESTRA del producto
final: lo que manda son sus columnas (nombres, orden y tipo) y, para las filas que trae, sus valores.

Formas de conectarse (siempre en SOLO LECTURA):
- SQLite por ruta: un archivo .sqlite/.db en el disco del servidor (con Docker, dentro de ./output, que está montado);
- SQLite subido: se guarda en output/reference_db/ por su hash;
- PostgreSQL: host, puerto, base, usuario y esquema. Las transacciones son READ ONLY.
La última base conectada se recuerda (output/reference_db/registry.json) para no tener que conectarla otra vez.
La CONTRASEÑA de PostgreSQL nunca se escribe en disco: queda en memoria del servidor; si se reinicia, se usa
REF_DB_PASS del .env (o hay que escribirla de nuevo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

REFERENCE_DIR = os.path.join("output", "reference_db")
REGISTRY_PATH = os.path.join(REFERENCE_DIR, "registry.json")
SQLITE_MAGIC = b"SQLite format 3\x00"
_DB_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_PG_PASSWORDS: Dict[str, str] = {}  # db_id -> contraseña (solo en memoria)
_PG_ENGINES: Dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Registro de bases conectadas
# ---------------------------------------------------------------------------

def _load_registry() -> Dict[str, Any]:
    try:
        with open(REGISTRY_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_registry(reg: Dict[str, Any]) -> None:
    os.makedirs(REFERENCE_DIR, exist_ok=True)
    with open(REGISTRY_PATH, "w", encoding="utf-8") as fh:
        json.dump(reg, fh, ensure_ascii=False, indent=2)


def _register(db_id: str, entry: Dict[str, Any]) -> None:
    reg = _load_registry()
    reg.setdefault("dbs", {})[db_id] = entry
    reg["current"] = db_id
    _save_registry(reg)


def _check_sqlite_file(path: str) -> None:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"No existe el archivo '{path}' en el servidor.")
    with open(path, "rb") as fh:
        if fh.read(16) != SQLITE_MAGIC:
            raise ValueError("El archivo no es una base SQLite (falta la cabecera 'SQLite format 3').")


def connect_path(path: str) -> Dict[str, Any]:
    """Conecta una base SQLite que ya está en el disco del servidor (no la copia)."""
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("Escribe la ruta del archivo SQLite.")
    full = os.path.abspath(os.path.expanduser(raw))
    _check_sqlite_file(full)
    db_id = hashlib.sha256(("path:" + os.path.normcase(full)).encode("utf-8")).hexdigest()[:16]
    _register(db_id, {"kind": "path", "path": full, "filename": os.path.basename(full)})
    return describe(db_id)


def connect_postgres(host: str, port: int, database: str, user: str, password: str = "",
                     schema: str = "") -> Dict[str, Any]:
    """Conecta una base PostgreSQL de referencia (solo lectura). La contraseña queda solo en memoria."""
    host, database, user, schema = (host or "").strip(), (database or "").strip(), (user or "").strip(), (schema or "").strip()
    if not (host and database and user):
        raise ValueError("Faltan host, base de datos o usuario.")
    port = int(port or 5432)
    db_id = hashlib.sha256(f"pg:{user}@{host}:{port}/{database}/{schema}".encode("utf-8")).hexdigest()[:16]
    entry = {"kind": "postgres", "host": host, "port": port, "database": database, "user": user, "schema": schema,
             "filename": f"{database} ({host}:{port})"}
    if password:
        _PG_PASSWORDS[db_id] = password
    old = _PG_ENGINES.pop(db_id, None)
    if old is not None:
        old.dispose()
    try:  # prueba la conexión antes de registrarla
        from sqlalchemy import text
        with _engine_for(db_id, entry).connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        _PG_ENGINES.pop(db_id, None)
        msg = str(getattr(exc, "orig", exc)).strip().splitlines()[0][:200]
        raise ConnectionError(f"No se pudo conectar a {host}:{port}/{database} como {user}: {msg}")
    _register(db_id, entry)
    return describe(db_id)


def _entry(db_id: str) -> Dict[str, Any]:
    if not _DB_ID_RE.match(db_id or ""):
        raise ValueError("Identificador de base inválido.")
    return (_load_registry().get("dbs") or {}).get(db_id) or {}


def _password_for(db_id: str) -> str:
    """La escrita en pantalla (memoria) o REF_DB_PASS. El .env se lee al momento: guardarla ahí basta, sin reiniciar."""
    if _PG_PASSWORDS.get(db_id):
        return _PG_PASSWORDS[db_id]
    try:
        from dotenv import dotenv_values
        from core.config import ENV_PATH
        value = dotenv_values(ENV_PATH).get("REF_DB_PASS")
        if value:
            return value
    except Exception:
        pass
    return os.getenv("REF_DB_PASS", "")


def _engine_for(db_id: str, entry: Dict[str, Any]):
    from sqlalchemy import create_engine
    from sqlalchemy.engine import URL
    if db_id in _PG_ENGINES:
        return _PG_ENGINES[db_id]
    password = _password_for(db_id)
    url = URL.create("postgresql+psycopg2", username=entry["user"], password=password or None,
                     host=entry["host"], port=int(entry["port"]), database=entry["database"])
    eng = create_engine(url, connect_args={"connect_timeout": 5, "options": "-c default_transaction_read_only=on"},
                        pool_pre_ping=True)
    if password:  # sin contraseña no se guarda: la próxima vez puede que ya esté en el .env
        _PG_ENGINES[db_id] = eng
    return eng


def _is_pg(db_id: str) -> bool:
    return _entry(db_id).get("kind") == "postgres"


def save_reference_db(content: bytes, filename: str) -> Dict[str, Any]:
    """Guarda una base subida desde el navegador en output/reference_db/<hash>.sqlite."""
    if not content.startswith(SQLITE_MAGIC):
        raise ValueError("El archivo no es una base SQLite (falta la cabecera 'SQLite format 3').")
    db_id = hashlib.sha256(content).hexdigest()[:16]
    os.makedirs(REFERENCE_DIR, exist_ok=True)
    path = os.path.join(REFERENCE_DIR, f"{db_id}.sqlite")
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(content)
    _register(db_id, {"kind": "upload", "path": os.path.abspath(path), "filename": filename or ""})
    return describe(db_id)


def current() -> Optional[Dict[str, Any]]:
    """La última base conectada, si sigue disponible."""
    db_id = _load_registry().get("current")
    if not db_id:
        return None
    try:
        return describe(db_id)
    except Exception as exc:
        entry = _entry(db_id)
        if entry.get("kind") == "postgres":  # p. ej. el servidor se reinició y no hay contraseña: rellenar el formulario
            return {"db_id": db_id, "kind": "postgres", "host": entry["host"], "port": entry["port"],
                    "database": entry["database"], "user": entry["user"], "schema": entry.get("schema") or "",
                    "tables": [], "error": str(getattr(exc, "orig", exc)).strip().splitlines()[0][:200]}
        return None


def db_path(db_id: str) -> str:
    entry = _entry(db_id)
    if entry.get("kind") == "postgres":
        raise ValueError("La base de referencia es PostgreSQL, no un archivo.")
    path = entry.get("path") or os.path.join(REFERENCE_DIR, f"{db_id}.sqlite")
    if not os.path.exists(path):
        raise FileNotFoundError("La base de referencia ya no está disponible en el servidor: conéctala otra vez.")
    return path


def db_filename(db_id: str) -> str:
    entry = (_load_registry().get("dbs") or {}).get(db_id) or {}
    return entry.get("filename") or ""


def describe(db_id: str) -> Dict[str, Any]:
    entry = _entry(db_id)
    if entry.get("kind") == "postgres":
        return {"db_id": db_id, "kind": "postgres", "host": entry["host"], "port": entry["port"],
                "database": entry["database"], "user": entry["user"], "schema": entry.get("schema") or "",
                "path": f"postgresql://{entry['user']}@{entry['host']}:{entry['port']}/{entry['database']}",
                "filename": entry.get("filename"), "size_mb": None,
                "has_password": bool(_password_for(db_id)),
                "tables": list_tables(db_id)}
    path = db_path(db_id)
    return {"db_id": db_id, "kind": entry.get("kind", "upload"), "path": path,
            "filename": entry.get("filename") or os.path.basename(path),
            "size_mb": round(os.path.getsize(path) / 1024 / 1024, 2), "tables": list_tables(db_id)}


# ---------------------------------------------------------------------------
# Lectura (solo lectura)
# ---------------------------------------------------------------------------

def _connect(db_id: str) -> sqlite3.Connection:
    uri = "file:" + os.path.abspath(db_path(db_id)).replace("\\", "/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _qi(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _pg_list_tables(db_id: str) -> List[Dict[str, Any]]:
    from sqlalchemy import text
    entry = _entry(db_id)
    schema = entry.get("schema") or ""
    where = "c.table_schema = :s" if schema else "c.table_schema NOT IN ('pg_catalog','information_schema')"
    with _engine_for(db_id, entry).connect() as conn:
        cols = conn.execute(text(
            f"SELECT c.table_schema, c.table_name, c.column_name, c.data_type FROM information_schema.columns c "
            f"WHERE {where} ORDER BY c.table_schema, c.table_name, c.ordinal_position"), {"s": schema}).fetchall()
        est = {(r[0], r[1]): r[2] for r in conn.execute(text(
            "SELECT n.nspname, c.relname, c.reltuples::bigint FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind IN ('r','v','m','p')")).fetchall()}
    tables: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for sch, tab, col, typ in cols:
        t = tables.setdefault((sch, tab), {"name": tab if sch == "public" else f"{sch}.{tab}", "kind": "table",
                                           "rows": None, "columns": [], "declared_types": {}})
        t["columns"].append(col)
        t["declared_types"][col] = typ
    for key, t in tables.items():
        n = est.get(key)
        t["rows"] = int(n) if n is not None and n >= 0 else None
        t["rows_estimated"] = True
    return sorted(tables.values(), key=lambda t: t["name"])


def _pg_split(name: str, entry: Dict[str, Any]) -> Tuple[str, str]:
    if "." in name and not name.startswith('"'):
        sch, tab = name.split(".", 1)
        return sch, tab
    return (entry.get("schema") or "public"), name


def list_tables(db_id: str) -> List[Dict[str, Any]]:
    if _is_pg(db_id):
        return _pg_list_tables(db_id)
    out = []
    with _connect(db_id) as conn:
        rows = conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        for n, kind in rows:
            info = conn.execute(f"PRAGMA table_info({_qi(n)})").fetchall()
            try:
                count = conn.execute(f"SELECT COUNT(*) FROM {_qi(n)}").fetchone()[0]
            except sqlite3.Error:
                count = None
            out.append({"name": n, "kind": kind, "rows": count,
                        "columns": [r[1] for r in info],
                        "declared_types": {r[1]: (r[2] or "") for r in info}})
    return out


def _table_names(conn) -> set:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def _cell_text(v: Any) -> str:
    """Como quedaría en un CSV: None -> '', 12.0 -> '12', bytes -> utf-8."""
    if v is None:
        return ""
    if isinstance(v, float):
        if pd.isna(v):
            return ""
        return str(int(v)) if v.is_integer() else repr(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", errors="replace")
    import datetime as _dt
    from decimal import Decimal
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ")
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return str(v)


def _text_series(s: pd.Series) -> pd.Series:
    from core.client_csv_compare import map_unique
    return map_unique(s, _cell_text)


def _as_text(df: pd.DataFrame) -> pd.DataFrame:
    """Toda la tabla como texto, con _cell_text calculado una vez por valor distinto."""
    if df.empty:
        return df.astype(str)
    return pd.DataFrame({c: _text_series(df[c]) for c in df.columns}, index=df.index)[list(df.columns)]


def count_rows(db_id: str, table: str) -> Optional[int]:
    """Conteo exacto (en PostgreSQL con tope de 30 s; si tarda más, None)."""
    if not _is_pg(db_id):
        with _connect(db_id) as conn:
            return conn.execute(f"SELECT COUNT(*) FROM {_qi(table)}").fetchone()[0]
    from sqlalchemy import text
    entry = _entry(db_id)
    sch, tab = _pg_split(table, entry)
    try:
        with _engine_for(db_id, entry).connect() as conn:
            conn.execute(text("SET statement_timeout = 30000"))
            return int(conn.execute(text(f"SELECT COUNT(*) FROM {_qi(sch)}.{_qi(tab)}")).scalar())
    except Exception:
        return None


DEFAULT_SAMPLE_ROWS = 50_000


def _date_column(cols: List[str]) -> Optional[str]:
    """Columna de fecha de la tabla de referencia (Fecha / tiempo), si tiene."""
    from core.client_csv_compare import _plain
    by = {_plain(c): c for c in cols}
    return by.get("fecha") or by.get("tiempo")


def read_sample(db_id: str, table: str, max_rows: Optional[int] = DEFAULT_SAMPLE_ROWS,
                date_from: str = "", date_to: str = "") -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Muestra de la tabla de referencia para comparar, leída en la base (no en Python):
    - rango de fechas opcional sobre la columna Fecha/tiempo (texto 'AAAA-MM-DD...' o tipo fecha);
    - tope de filas: las MÁS RECIENTES (ORDER BY fecha DESC), para que el producto se recorte a esos periodos;
    - en PostgreSQL cada columna se pide como ::text (la conversión la hace la base)."""
    max_rows = int(max_rows) if max_rows else None
    date_from, date_to = (date_from or "").strip()[:10], (date_to or "").strip()[:10]
    for d in (date_from, date_to):
        if d and not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            raise ValueError(f"Fecha inválida '{d}': usa AAAA-MM-DD.")
    info: Dict[str, Any] = {"max_rows": max_rows, "date_from": date_from or None, "date_to": date_to or None}

    if _is_pg(db_id):
        from sqlalchemy import text
        entry = _entry(db_id)
        sch, tab = _pg_split(table, entry)
        with _engine_for(db_id, entry).connect() as conn:
            cols = [r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = :t "
                "ORDER BY ordinal_position"), {"s": sch, "t": tab}).fetchall()]
            if not cols:
                raise KeyError(f"La tabla '{table}' no existe en la base de referencia.")
            dcol = _date_column(cols)
            dexpr = f"left({_qi(dcol)}::text, 10)" if dcol else None
            sql = "SELECT " + ", ".join(f"{_qi(c)}::text AS {_qi(c)}" for c in cols) + f" FROM {_qi(sch)}.{_qi(tab)}"
            where, params = [], {}
            if dexpr and date_from:
                where.append(f"{dexpr} >= :dfrom")
                params["dfrom"] = date_from
            if dexpr and date_to:
                where.append(f"{dexpr} <= :dto")
                params["dto"] = date_to
            if where:
                sql += " WHERE " + " AND ".join(where)
            if dexpr:
                sql += f" ORDER BY {dexpr} DESC"
            if max_rows:
                sql += f" LIMIT {max_rows + 1}"
            conn.execute(text("SET statement_timeout = 300000"))
            res = conn.execute(text(sql), params)
            rows = res.fetchall()
        df = pd.DataFrame([tuple(r) for r in rows], columns=cols, dtype=object).fillna("")
    else:
        with _connect(db_id) as conn:
            if table not in _table_names(conn):
                raise KeyError(f"La tabla '{table}' no existe en la base de referencia.")
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({_qi(table)})")]
            dcol = _date_column(cols)
            dexpr = f"substr({_qi(dcol)}, 1, 10)" if dcol else None
            sql, params = f"SELECT * FROM {_qi(table)}", []
            where = []
            if dexpr and date_from:
                where.append(f"{dexpr} >= ?")
                params.append(date_from)
            if dexpr and date_to:
                where.append(f"{dexpr} <= ?")
                params.append(date_to)
            if where:
                sql += " WHERE " + " AND ".join(where)
            if dexpr:
                sql += f" ORDER BY {dexpr} DESC"
            if max_rows:
                sql += f" LIMIT {max_rows + 1}"
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description]
            rows = cur.fetchall()
        df = pd.DataFrame(rows, columns=names, dtype=object)
        df = _as_text(df)

    info["truncated"] = bool(max_rows and len(df) > max_rows)
    if info["truncated"]:
        df = df.iloc[:max_rows]
    info["date_column"] = dcol
    info["rows_read"] = int(len(df))
    # Orden original de la tabla (por fecha ascendente), como se ve en la base
    if dcol and not df.empty:
        df = df.iloc[::-1].reset_index(drop=True)
    info["span"] = date_span(df)
    return df, info


def distinct_values(db_id: str, table: str, columns: List[str], limit: int = 20_000) -> pd.DataFrame:
    """Combinaciones distintas de unas columnas (SELECT DISTINCT en la base, solo lectura). Sirve para armar o
    revisar catálogos (ej. estación -> departamento, provincia...) sin traer millones de filas."""
    if not columns:
        raise ValueError("Indica las columnas.")
    limit = max(1, min(int(limit), 200_000))
    if _is_pg(db_id):
        from sqlalchemy import text
        entry = _entry(db_id)
        sch, tab = _pg_split(table, entry)
        with _engine_for(db_id, entry).connect() as conn:
            real = [r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = :t"),
                {"s": sch, "t": tab}).fetchall()]
            bad = [c for c in columns if c not in real]
            if bad:
                raise KeyError(f"Columnas que no existen en '{table}': {', '.join(bad)}")
            cols = ", ".join(f"{_qi(c)}::text AS {_qi(c)}" for c in columns)
            conn.execute(text("SET statement_timeout = 300000"))
            res = conn.execute(text(f"SELECT DISTINCT {cols} FROM {_qi(sch)}.{_qi(tab)} LIMIT {limit}"))
            df = pd.DataFrame([tuple(r) for r in res.fetchall()], columns=columns, dtype=object)
        return df.fillna("")
    with _connect(db_id) as conn:
        real = [r[1] for r in conn.execute(f"PRAGMA table_info({_qi(table)})")]
        bad = [c for c in columns if c not in real]
        if bad:
            raise KeyError(f"Columnas que no existen en '{table}': {', '.join(bad)}")
        cur = conn.execute(f"SELECT DISTINCT {', '.join(_qi(c) for c in columns)} FROM {_qi(table)} LIMIT {limit}")
        df = pd.DataFrame(cur.fetchall(), columns=columns, dtype=object)
    return _as_text(df)


def date_span(df: pd.DataFrame) -> Optional[Tuple[str, str]]:
    """Primer y último día que cubre la muestra (por Fecha/tiempo o por Año/Mes/Día)."""
    from core.client_csv_compare import _plain, _month_number
    if df is None or df.empty:
        return None
    by = {_plain(c): c for c in df.columns}
    dcol = by.get("fecha") or by.get("tiempo")
    if dcol:
        t = pd.to_datetime(df[dcol].astype(str).str[:10], errors="coerce").dropna()
        if not t.empty:
            return t.min().strftime("%Y-%m-%d"), t.max().strftime("%Y-%m-%d")
    ycol = by.get("ano") or by.get("anio")
    if not ycol:
        return None
    y = pd.to_numeric(df[ycol], errors="coerce")
    mcol, dycol = by.get("mes"), by.get("dia")
    m = df[mcol].map(_month_number) if mcol else pd.Series(1, index=df.index)
    d = pd.to_numeric(df[dycol], errors="coerce") if dycol else pd.Series(1, index=df.index)
    start = pd.to_datetime(pd.DataFrame({"year": y, "month": m, "day": d.fillna(1)}), errors="coerce").dropna()
    if start.empty:
        return None
    lo, hi = start.min(), start.max()
    if not dycol:  # sin día: hasta fin de mes (o de año si tampoco hay mes)
        hi = (hi + pd.offsets.MonthEnd(0)) if mcol else (hi + pd.offsets.YearEnd(0))
    return lo.strftime("%Y-%m-%d"), hi.strftime("%Y-%m-%d")


def read_table(db_id: str, table: str, limit: Optional[int] = None, offset: int = 0,
               order_first: bool = False) -> pd.DataFrame:
    """Tabla como texto (igual que se lee el CSV del cliente)."""
    if _is_pg(db_id):
        from sqlalchemy import text
        entry = _entry(db_id)
        sch, tab = _pg_split(table, entry)
        with _engine_for(db_id, entry).connect() as conn:
            names = {(r[0], r[1]) for r in conn.execute(text(
                "SELECT table_schema, table_name FROM information_schema.tables")).fetchall()}
            if (sch, tab) not in names:
                raise KeyError(f"La tabla '{table}' no existe en la base de referencia.")
            sql = f"SELECT * FROM {_qi(sch)}.{_qi(tab)}"
            if order_first:
                sql += " ORDER BY 1"
            if limit is not None:
                sql += f" LIMIT {int(limit)} OFFSET {max(0, int(offset))}"
            res = conn.execute(text(sql))
            cols = list(res.keys())
            rows = res.fetchall()
        df = pd.DataFrame([tuple(r) for r in rows], columns=cols, dtype=object)
        return _as_text(df)
    with _connect(db_id) as conn:
        if table not in _table_names(conn):
            raise KeyError(f"La tabla '{table}' no existe en la base de referencia.")
        sql = f"SELECT * FROM {_qi(table)}"
        if limit is not None:
            sql += f" LIMIT {int(limit)} OFFSET {max(0, int(offset))}"
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols, dtype=object)
    return _as_text(df)


# ---------------------------------------------------------------------------
# Tipos de columna (lo que manda en una muestra)
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")
_INT_RE = re.compile(r"^-?\d+$")


def infer_kind(values: pd.Series) -> str:
    """'fecha', 'entero', 'decimal', 'texto' o 'vacía', mirando los valores (en SQLite el tipo declarado no obliga)."""
    v = _text_series(values).str.strip()
    return _kind_of_text(v[~v.isin(["", ".", "-"])])


def _kind_of_text(v: pd.Series) -> str:
    """Igual que infer_kind, sobre texto ya limpio y sin vacíos; las pruebas se hacen sobre los valores distintos."""
    if v.empty:
        return "vacía"
    u = pd.Series(v.unique())
    w = v.value_counts().reindex(u).to_numpy()  # peso de cada valor distinto (para el 95 %)
    total = w.sum()
    if (u.str.match(_DATE_RE).to_numpy() * w).sum() / total >= 0.95:
        return "fecha"
    num = pd.to_numeric(u, errors="coerce").notna().to_numpy()
    if (num * w).sum() / total >= 0.95:
        return "entero" if u[num].str.match(_INT_RE).all() else "decimal"
    return "texto"


def column_profile(df: pd.DataFrame, max_examples: int = 3) -> List[Dict[str, Any]]:
    out = []
    for c in df.columns:
        s = df[c]
        txt = _text_series(s).str.strip()
        filled = txt[~txt.isin(["", ".", "-"])]
        out.append({"column": str(c), "kind": _kind_of_text(filled), "empty": int(len(txt) - len(filled)),
                    "distinct": int(filled.nunique()), "examples": list(dict.fromkeys(filled.tolist()))[:max_examples]})
    return out


def _longest_increasing(pairs: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Subsecuencia más larga de pares (pos_ref, pos_nuestra) con pos_nuestra creciente (pares ya en orden de ref)."""
    best: List[List[Tuple[int, int]]] = []
    for p in pairs:
        cands = [seq for seq in best if seq[-1][1] < p[1]]
        best.append((max(cands, key=len) if cands else []) + [p])
    return max(best, key=len) if best else []


def compare_columns(ours: pd.DataFrame, ref: pd.DataFrame) -> Dict[str, Any]:
    """Columna por columna, en el orden de la referencia: ¿existe?, ¿misma posición?, ¿mismo tipo?"""
    from core.client_csv_compare import _plain
    o_prof = {p["column"]: p for p in column_profile(ours)}
    r_prof = column_profile(ref)
    o_cols = [str(c) for c in ours.columns]
    o_plain = {_plain(c): c for c in o_cols}
    # Orden RELATIVO: entre las columnas que ambos tienen, las fuera de orden son las que no están en la
    # subsecuencia creciente más larga. Así una columna que falta al inicio no marca todas las demás como 'orden'.
    pairs = []
    for i, rp in enumerate(r_prof):
        mine = rp["column"] if rp["column"] in o_prof else o_plain.get(_plain(rp["column"]))
        if mine:
            pairs.append((i, o_cols.index(mine)))
    in_order = {i for i, _ in _longest_increasing(pairs)}
    # Posición que tendría en nuestra salida si estuviera ordenada como la referencia
    expected = {i: k + 1 for k, (i, _) in enumerate(pairs)}
    rows, ok_all = [], True
    for i, rp in enumerate(r_prof):
        name = rp["column"]
        mine = name if name in o_prof else o_plain.get(_plain(name))
        op = o_prof.get(mine) if mine else None
        status, notes = "ok", []
        if op is None:
            status = "falta"
            notes.append("No existe en nuestro producto.")
        else:
            if mine != name:
                status = "nombre"
                notes.append(f"Se llama '{mine}' (difiere en mayúsculas, acentos o espacios).")
            pos = o_cols.index(mine)
            if i not in in_order:
                notes.append(f"Fuera de orden: es nuestra columna {pos + 1}; con el orden de la referencia "
                             f"debería ir {expected[i]}ª entre las que tenemos en común.")
                status = "orden" if status == "ok" else status
            compatible = {rp["kind"], op["kind"]} <= {"entero", "decimal"} or "vacía" in (rp["kind"], op["kind"])
            if rp["kind"] != op["kind"] and not compatible:
                notes.append(f"Tipo distinto: referencia {rp['kind']}, nuestro {op['kind']}.")
                status = "tipo" if status == "ok" else status
        ok_all &= status == "ok"
        rows.append({"position": i + 1, "column": name, "ours": mine, "ref_kind": rp["kind"],
                     "our_kind": op["kind"] if op else None, "ref_examples": rp["examples"],
                     "our_examples": op["examples"] if op else [], "status": status, "notes": notes})
    matched = {r["ours"] for r in rows if r["ours"]}
    extra = [c for c in o_cols if c not in matched]
    return {"identical": ok_all and not extra, "columns": rows, "extra": extra,
            "ref_count": len(r_prof), "our_count": len(o_cols),
            "matched": sum(1 for r in rows if r["status"] == "ok")}


# ---------------------------------------------------------------------------
# Ayudas para elegir tabla y nivel
# ---------------------------------------------------------------------------

def suggest_table(tables: List[Dict[str, Any]], product_code: str) -> Optional[str]:
    """La tabla cuyo nombre contiene el código del producto; si hay una sola tabla, esa."""
    code = (product_code or "").strip().lower()
    if code:
        hits = [t["name"] for t in tables if code in t["name"].lower()]
        if hits:
            return sorted(hits, key=len)[0]
    return tables[0]["name"] if len(tables) == 1 else None


def detect_level(ref_cols: List[str], csv_headers: List[str], table_cols: List[str]) -> Tuple[str, Dict[str, int]]:
    """'csv' si la tabla se parece al CSV del cliente, 'tabla' si se parece a la tabla del producto."""
    from core.client_csv_compare import _plain
    ref, ref_plain = set(map(str, ref_cols)), {_plain(c) for c in ref_cols}

    def score(cols):  # nombre exacto vale más: 'valor' (tabla) vs 'Valor' (CSV) empatan sin mayúsculas
        return 2 * len(ref & set(map(str, cols))) + len(ref_plain & {_plain(c) for c in cols})
    hit_csv, hit_tab = score(csv_headers), score(table_cols)
    return ("tabla" if hit_tab > hit_csv else "csv"), {"csv": hit_csv, "tabla": hit_tab}
