"""Parámetros reales con los que el test oficial de V2 ejecuta un robot de conversión.

models/conversion/tests/test_conversion.py (data-processing-platform) NO usa valores por
defecto: lee key_words, page_number, decimal_separator y converted_report_path de la tabla
`report` de platform_db. El validador y la IA deben usar exactamente esos valores; por
ejemplo, D_BO_000000130_01 tiene page_number = 0 y key_words = NULL.
"""

from typing import Any, Dict, Optional, Tuple


def fetch_report_params(report_code: str, cfg: Dict[str, Any], timeout: int = 5) -> Tuple[Optional[Dict[str, Any]], str]:
    """Devuelve (params, mensaje). params es None si no hay conexión o el reporte no existe."""
    try:
        from sqlalchemy import create_engine, text
    except ImportError:
        return None, "sqlalchemy no está instalado"

    try:
        url = (
            f"postgresql+psycopg2://{cfg['db_user']}:{cfg['db_pass']}"
            f"@{cfg['db_host']}:{cfg['db_port']}/{cfg['db_name']}"
        )
        engine = create_engine(url, connect_args={"connect_timeout": timeout})
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT key_words, page_number, decimal_separator, converted_report_path "
                    "FROM report WHERE code = :code"
                ),
                {"code": report_code},
            ).mappings().first()
        engine.dispose()
    except Exception as exc:
        return None, f"no se pudo consultar platform_db: {str(exc).splitlines()[0][:200]}"

    if not row:
        return None, f"el reporte {report_code} no existe en la tabla report"

    page = row["page_number"]
    params = {
        "key_words": row["key_words"],
        "page_number": int(page) if page is not None else None,
        "decimal_separator": row["decimal_separator"] or ",",
        "template_path": row["converted_report_path"] or "",
    }
    return params, (
        f"page_number={params['page_number']!r}, key_words={params['key_words']!r}, "
        f"decimal_separator={params['decimal_separator']!r}"
    )
