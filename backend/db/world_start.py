"""The day every world begins.

A LEAF on purpose: nothing but datetime. `population_engine` re-exports it as START_DATE, but a
hot path must never import population_engine to learn the date - that drags in world-gen (openai,
the map generator, scipy through bond_rules, a stdout reconfigure), which once cost 40 s of cold
import on a request path (main.py, the _TWO_WAY_TRAITS note) and, on 11-23, changed what
hall_overflow_probe saw when drama_engine.ensure_seeded pulled it in mid-probe.
"""
import datetime

START_DATE = datetime.date(1066, 1, 1)
