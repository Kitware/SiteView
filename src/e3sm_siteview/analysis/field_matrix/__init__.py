from e3sm_siteview.analysis import register_analysis
from e3sm_siteview.analysis.field_matrix.view import NAME, FieldMatrix

register_analysis(NAME, FieldMatrix)

__all__ = ["NAME", "FieldMatrix"]
