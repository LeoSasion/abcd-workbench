import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from semantic_units import (
    extract_normalized_threshold,
    infer_field_unit,
    normalize_ratio_threshold,
    validate_formula_units,
)

assert normalize_ratio_threshold("20%")["internalValue"] == 0.2
assert normalize_ratio_threshold("0.2")["internalValue"] == 0.2
assert normalize_ratio_threshold("百分之二十", explicit_percent=True)["internalValue"] == 0.2
try:
    normalize_ratio_threshold("20")
except ValueError as error:
    assert "加 %" in str(error)
else:
    raise AssertionError("裸值 20 不得静默解释为 20%")
assert extract_normalized_threshold("小于百分之二十")["internalValue"] == 0.2
assert infer_field_unit("退商品金额（元）") == "currency"
assert infer_field_unit("退款金额比例") == "ratio"
assert infer_field_unit("conversion_rate") == "ratio"
assert infer_field_unit("price") == "currency"
assert infer_field_unit("记录条数") == "count"
assert validate_formula_units("SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])<0.2")["ok"] is True
invalid = validate_formula_units("SAFE_DIVIDE([退商品金额（元）],[应付金额（元）])<20")
assert invalid["ok"] is False and "0-1" in invalid["errors"][0]
generic_ratio_invalid = validate_formula_units("[conversion_rate]<20")
assert generic_ratio_invalid["ok"] is False and "0-1" in generic_ratio_invalid["errors"][0]
identifier_sum = validate_formula_units("SUM([主订单编号])")
assert identifier_sum["ok"] is False and "不能求和" in identifier_sum["errors"][0]

print("semantic units regression: ok")
