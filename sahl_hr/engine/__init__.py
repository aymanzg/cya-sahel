"""Sahl HR calculation engine.

Pure functions only: they take plain values (dates, numbers, lists) and return
plain values, so every rule can be tested without a database. The Frappe side
(sahl_hr.overrides) gathers the inputs from HRMS and writes the results back.
"""
