"""Physician treatment engine: medicine skill challenges for treating Wounded and Ill/Feverish characters.

Delegates to `db.conditions.treat` (Phase B1a unified condition model).
"""
from db import conditions


def treat_patient(conn, physician_cid, patient_cid, condition_name, now_min):
    """Attempt medical treatment on a patient with a physical condition."""
    return conditions.treat(
        conn, physician_cid, patient_cid, now_min, condition_name=condition_name
    )
