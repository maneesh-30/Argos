"""Streamlit UI layer for Argos: one module per page region, so app.py stays a thin entry point.

Every piece of untrusted text is rendered through ``argos.ui_safety``; these modules only lay it out.
"""
