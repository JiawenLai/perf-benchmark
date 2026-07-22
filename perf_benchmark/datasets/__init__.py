"""Streaming dataset preparation and disk-backed selection.

Subpackages are organized by extension point:

``adapters``
    Convert a source record into a canonical request.
``recipes``
    Describe dataset-specific field mappings and conversation formats.
``io``
    Read physical file/source formats without interpreting request semantics.
``pipeline``
    Prepare, build, select, persist, and stream workload units.
``tokenization``
    Resolve local tokenizers and provide token counters.
"""
