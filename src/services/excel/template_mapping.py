"""显式映射、业务字段约束与原始坐标的填写计划。"""

from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from typing import Any, Literal

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils.cell import column_index_from_string, range_boundaries
from openpyxl.worksheet.cell_range import CellRange
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class TemplateError(ValueError):
    def __init__(self, code, message, field_path=None, **location):
        super().__init__(message)
        self.code = code
        self.field_path = field_path
        self.location = location

    def as_result(self):
        result = {"success": False, "error_code": self.code, "error": str(self), **self.location}
        if self.field_path:
            result["field_path"] = self.field_path
        if self.code == "missing_data":
            result["needs_data"] = True
        return result


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ValueSpec(_Model):
    type: Literal["auto", "text", "number", "integer", "boolean", "date", "datetime"] = "auto"
    required: bool = False


class FieldBinding(ValueSpec):
    sheet: str
    cell: str


class TableBinding(_Model):
    sheet: str
    area: str
    resize: Literal["fixed", "whole_rows"] = "fixed"
    sample_rows: list[int] | None = None
    columns: dict[str, str] = Field(default_factory=dict)
    column_actions: dict[str, Literal["keep_formula", "keep_fixed", "clear"]] = Field(default_factory=dict)
    column_types: dict[str, ValueSpec] = Field(default_factory=dict)
    empty_rows: Literal["remove", "keep_blank"] | None = None


class TemplateMapping(_Model):
    template_sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    fields: dict[str, FieldBinding] = Field(default_factory=dict)
    tables: dict[str, TableBinding] = Field(default_factory=dict)


class TableContract(_Model):
    columns: dict[str, ValueSpec] = Field(default_factory=dict)
    min_rows: int = Field(0, ge=0)
    max_rows: int | None = Field(None, ge=0)


class FieldContract(_Model):
    fields: dict[str, ValueSpec] = Field(default_factory=dict)
    tables: dict[str, TableContract] = Field(default_factory=dict)


class TemplateData(_Model):
    fields: dict[str, Any] = Field(default_factory=dict)
    tables: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


def parse_request(model, value, key):
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        path = ".".join((key, *(str(part) for part in issue["loc"])))
        raise TemplateError(f"invalid_{key}", issue["msg"], path) from None


def excel_range(value, field_path):
    try:
        left, top, right, bottom = range_boundaries(value)
        if all(item is not None for item in (left, top, right, bottom)) and (
            1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576
        ):
            return CellRange(min_col=left, min_row=top, max_col=right, max_row=bottom)
    except (TypeError, ValueError):
        pass
    raise TemplateError("invalid_mapping", "请指定有效的 A1 坐标或区域", field_path)


def _column(value, field_path):
    try:
        column = column_index_from_string(value)
        if column <= 16384:
            return column
    except (TypeError, ValueError):
        pass
    raise TemplateError("invalid_mapping", "请指定有效的列字母", field_path)


def _value(value, spec, path, missing):
    if value is None or value == "" and spec.required:
        if spec.required:
            missing.append({"field_path": path, "message": "缺少必填字段"})
        return None
    kind = spec.type
    if kind == "text" or kind == "auto" and isinstance(value, str):
        if isinstance(value, str) and len(value.encode("utf-16-le", errors="surrogatepass")) <= 65534:
            if not ILLEGAL_CHARACTERS_RE.search(value):
                return value
    if kind in ("number", "integer", "auto") and type(value) in (int, float):
        try:
            if (kind != "integer" or type(value) is int) and isfinite(value):
                return value
        except OverflowError:
            pass
    if kind in ("auto", "boolean") and type(value) is bool:
        return value
    if kind in ("auto", "date", "datetime"):
        try:
            if kind == "date" and isinstance(value, str):
                value = date.fromisoformat(value)
            if kind == "datetime" and isinstance(value, str):
                value = datetime.fromisoformat(value)
            if kind != "date" and isinstance(value, datetime) and value.tzinfo is None:
                return value
            if kind != "datetime" and type(value) is date:
                return value
        except ValueError:
            pass
    raise TemplateError("invalid_data", f"字段值不符合 {kind} 类型或 Excel 单元格限制", path)


@dataclass(frozen=True)
class FieldWrite:
    key: str
    sheet: str
    row: int
    column: int
    value: Any


@dataclass(frozen=True)
class TablePlan:
    key: str
    sheet: str
    bounds: CellRange
    whole_rows: bool
    rows: list[dict[int, Any]]
    actions: dict[int, str]
    field_by_column: dict[int, str]
    output_slots: int

    @property
    def sample_count(self):
        return self.bounds.max_row - self.bounds.min_row + 1

    @property
    def delta(self):
        return self.output_slots - self.sample_count


def table_output_slots(sample_count, whole_rows, row_count, empty_rows):
    return max(row_count, int(empty_rows == "keep_blank")) if whole_rows else sample_count


def _check_keys(model_keys, provided, path, code):
    extra = set(provided) - set(model_keys)
    if extra:
        raise TemplateError(code, "字段或明细未声明", f"{path}.{min(extra)}")


def compile_plan(mapping: TemplateMapping, data: TemplateData, contract: FieldContract | None):
    if not (mapping.fields or mapping.tables):
        raise TemplateError("invalid_mapping", "请至少绑定一个字段或明细区域", "mapping")
    _check_keys(mapping.fields, data.fields, "data.fields", "invalid_data")
    _check_keys(mapping.tables, data.tables, "data.tables", "invalid_data")
    if contract is not None:
        _check_keys(contract.fields, mapping.fields, "mapping.fields", "invalid_mapping")
        _check_keys(contract.tables, mapping.tables, "mapping.tables", "invalid_mapping")
        for key, spec in contract.fields.items():
            if spec.required and key not in mapping.fields:
                raise TemplateError("invalid_mapping", "必填字段尚未绑定", f"mapping.fields.{key}")
        for key in contract.tables:
            if key not in mapping.tables:
                raise TemplateError("invalid_mapping", "已声明的明细尚未绑定", f"mapping.tables.{key}")

    fields = []
    missing = []
    for key, binding in mapping.fields.items():
        bounds = excel_range(binding.cell, f"mapping.fields.{key}.cell")
        if bounds.min_row != bounds.max_row or bounds.min_col != bounds.max_col:
            raise TemplateError("invalid_mapping", "字段必须指向一个单元格", f"mapping.fields.{key}.cell")
        spec = contract.fields[key] if contract is not None else binding
        value = _value(data.fields.get(key), spec, f"data.fields.{key}", missing)
        fields.append(FieldWrite(key, binding.sheet, bounds.min_row, bounds.min_col, value))

    tables = []
    for key, binding in mapping.tables.items():
        path = f"mapping.tables.{key}"
        bounds = excel_range(binding.area, f"{path}.area")
        sample_count = bounds.max_row - bounds.min_row + 1
        whole_rows = binding.resize == "whole_rows"
        if (whole_rows or binding.sample_rows is not None) and (
            binding.sample_rows is None
            or len(binding.sample_rows) != sample_count
            or any(actual != bounds.min_row + i for i, actual in enumerate(binding.sample_rows))
        ):
            raise TemplateError(
                "invalid_mapping", "sample_rows 必须按原坐标覆盖明细区域的所有连续行", f"{path}.sample_rows"
            )

        spec = contract.tables[key] if contract is not None else None
        column_specs = spec.columns if spec is not None else binding.column_types
        if spec is not None:
            _check_keys(column_specs, binding.columns, f"{path}.columns", "invalid_mapping")
        else:
            _check_keys(binding.columns, column_specs, f"{path}.column_types", "invalid_mapping")
        for column_key, column_spec in column_specs.items():
            if column_spec.required and column_key not in binding.columns:
                raise TemplateError("invalid_mapping", "必填明细列尚未绑定", f"{path}.columns.{column_key}")
        columns, actions = _compile_columns(binding, bounds, path)

        data_path = f"data.tables.{key}"
        if key not in data.tables:
            missing.append({"field_path": data_path, "message": "请提供明细列表，允许无数据时传空列表"})
            continue
        records = data.tables[key]
        count = len(records)
        if spec is not None and count < spec.min_rows:
            missing.append({"field_path": data_path, "message": f"明细至少需要 {spec.min_rows} 行"})
            continue
        if spec is not None and spec.max_rows is not None and count > spec.max_rows:
            raise TemplateError("invalid_data", f"明细最多允许 {spec.max_rows} 行", data_path)
        if not whole_rows and count > sample_count:
            raise TemplateError("capacity_exceeded", "明细超出固定槽位容量，请调整模板或减少数据量", data_path,
                                sheet=binding.sheet, area=bounds.coord, actual_rows=count, capacity=sample_count)
        if whole_rows and count == 0 and binding.empty_rows is None:
            raise TemplateError("invalid_mapping", "伸缩区无明细时请指定 remove 或 keep_blank", f"{path}.empty_rows")
        output_slots = table_output_slots(sample_count, whole_rows, count, binding.empty_rows)
        values = []
        default_column = ValueSpec()
        for index, record in enumerate(records):
            row_path = f"{data_path}.{index}"
            _check_keys(columns, record, row_path, "invalid_data")
            values.append({
                column: _value(record.get(field), column_specs.get(field, default_column), f"{row_path}.{field}", missing)
                for field, column in columns.items()
            })
        tables.append(TablePlan(
            key, binding.sheet, bounds, whole_rows, values, actions, {column: field for field, column in columns.items()},
            output_slots,
        ))
    if missing:
        raise TemplateError("missing_data", "填写数据还缺少必填字段或明细", missing[0]["field_path"],
                            missing_fields=missing)
    return fields, tables


def _compile_columns(binding, bounds, path):
    columns = {}
    actions = {}
    sources = set()
    assignments = [
        (key, _column(column, f"{path}.columns.{key}"), "write") for key, column in binding.columns.items()
    ] + [
        (column, _column(column, f"{path}.column_actions.{column}"), action)
        for column, action in binding.column_actions.items()
    ]
    for key, column, action in assignments:
        if column in sources or not bounds.min_col <= column <= bounds.max_col:
            raise TemplateError("invalid_mapping", "明细列重复或超出声明范围", f"{path}.{'columns' if action == 'write' else 'column_actions'}.{key}")
        sources.add(column)
        actions[column] = action
        if action == "write":
            columns[key] = column
    if len(sources) != bounds.max_col - bounds.min_col + 1:
        raise TemplateError("invalid_mapping", "明细区域每列都需绑定字段或明确保留、清空", f"{path}.columns")
    return columns, actions
