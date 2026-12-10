"""Validate CSV files against explicit column contracts."""

from .core import Contract, ContractError, Issue, ValidationReport, validate_stream

__all__ = ["Contract", "ContractError", "Issue", "ValidationReport", "validate_stream"]
__version__ = "0.1.0"
