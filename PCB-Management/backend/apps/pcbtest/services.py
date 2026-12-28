import json
import math
import re
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.workorders.models import WorkOrder

from .models import ControlCommand, TestDevice, TestResult

MAX_CELLS = 64
MAX_RESULTS_PER_UPLOAD = 500
MAX_RESULT_METRICS_BYTES = 32 * 1024


class ApiError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def iso(value):
    return value.isoformat() if value is not None else None


def _text_value(value, field, max_length, allow_list=False):
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ApiError(f"{field} 必须是字符串。")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ApiError(f"{field} 的值无效。")
        value = str(value)
    elif isinstance(value, (list, tuple)) and allow_list:
        parts = [
            _text_value(item, field, max_length)
            for item in value
            if item is not None and str(item).strip()
        ]
        value = " / ".join(parts)
    elif not isinstance(value, str):
        raise ApiError(f"{field} 必须是字符串。")
    value = value.strip()
    if len(value) > max_length:
        raise ApiError(f"{field} 不能超过 {max_length} 个字符。")
    return value


def _first_present(payload, keys):
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return None


def _first_text(payload, keys, field, max_length, allow_list=False):
    return _text_value(
        _first_present(payload, keys),
        field,
        max_length,
        allow_list=allow_list,
    )


def _clean_number_list(value, field):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError(f"{field} 必须是数组。")
    if len(value) > MAX_CELLS * 8:
        raise ApiError(f"{field} 数组过长。")
    cleaned = []
    for item in value:
        if item is None:
            cleaned.append(None)
        elif isinstance(item, bool):
            raise ApiError(f"{field} 只能包含数字或 null。")
        elif isinstance(item, (int, float)):
            if isinstance(item, float) and not math.isfinite(item):
                raise ApiError(f"{field} 包含无效数值。")
            cleaned.append(item)
        elif isinstance(item, str):
            text = item.strip()
            if not text:
                cleaned.append(None)
                continue
            try:
                number = float(text)
            except ValueError as exc:
                raise ApiError(f"{field} 只能包含数字或 null。") from exc
            if not math.isfinite(number):
                raise ApiError(f"{field} 包含无效数值。")
            cleaned.append(int(number) if number.is_integer() and "." not in text else number)
        else:
            raise ApiError(f"{field} 只能包含数字或 null。")
    return cleaned


def _clean_preset_list(value, field):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError(f"{field} 必须是数组。")
    if len(value) > MAX_CELLS * 8:
        raise ApiError(f"{field} 数组过长。")
    cleaned = []
    for item in value:
        if isinstance(item, bool) or item is None:
            cleaned.append(item)
        elif isinstance(item, (int, float)):
            if isinstance(item, float) and not math.isfinite(item):
                raise ApiError(f"{field} 包含无效数值。")
            cleaned.append(item)
        elif isinstance(item, str):
            cleaned.append(item.strip()[:100])
        elif isinstance(item, dict):
            try:
                encoded = json.dumps(item, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ApiError(f"{field} 包含无效数据。") from exc
            if len(encoded) > 500:
                raise ApiError(f"{field} 单项数据过长。")
            cleaned.append(item)
        else:
            raise ApiError(f"{field} 包含不支持的数据类型。")
    return cleaned


def _clean_cell(raw, index):
    if not isinstance(raw, dict):
        raise ApiError(f"cells[{index}] 必须是 JSON 对象。")

    raw_cell_no = _first_present(raw, ("cellNo", "cell_no", "no"))
    if raw_cell_no is None or raw_cell_no == "":
        cell_no = index
    else:
        cell_no = _text_value(raw_cell_no, f"cells[{index}].cellNo", 30)

    raw_st = _first_present(raw, ("st", "status", "state"))
    st = _text_value(raw_st, f"cells[{index}].st", 20) or "die"
    st = st.lower()

    dimmtemp = _clean_number_list(
        _first_present(raw, ("dimmtemp", "dimm_temp", "dimmTemp")),
        f"cells[{index}].dimmtemp",
    )
    chambertemp = _clean_number_list(
        _first_present(raw, ("chambertemp", "chamber_temp", "chamberTemp")),
        f"cells[{index}].chambertemp",
    )
    dimm_preset = _clean_preset_list(
        _first_present(raw, ("dimmPreset", "dimm_preset", "dimmPresence")),
        f"cells[{index}].dimmPreset",
    )
    testing_item = _text_value(
        _first_present(raw, ("testingItem", "testing_item", "currentItem")),
        f"cells[{index}].testingItem",
        200,
    )
    return {
        "cellNo": cell_no,
        "st": st,
        "dimmtemp": dimmtemp,
        "chambertemp": chambertemp,
        "dimmPreset": dimm_preset,
        "testingItem": testing_item,
    }


def _derive_run_status(cells, explicit=""):
    if explicit:
        return explicit.lower()
    states = [cell.get("st", "") for cell in cells]
    if any(state == "running" for state in states):
        return "running"
    if any(state == "idle" for state in states):
        return "idle"
    if states:
        return "die"
    return ""


def normalize_device_status(payload, source_ip):
    if not isinstance(payload, dict):
        raise ApiError("请求体必须是 JSON 对象。")

    position = _first_text(
        payload,
        ("pos", "position", "location"),
        "pos",
        120,
        allow_list=True,
    )
    cabinet_no = _first_text(
        payload,
        ("cabinet_no", "cabinetNo", "cabinet", "rack"),
        "cabinet_no",
        50,
    )
    platform = _first_text(payload, ("platform",), "platform", 80)
    station_no = _first_text(
        payload,
        ("no", "station_no", "stationNo", "station"),
        "no",
        50,
    )
    raw_ip = payload.get("ip")
    if raw_ip is None or raw_ip == "":
        ip = source_ip or ""
    else:
        ip = _text_value(raw_ip, "ip", 64)

    raw_cells = _first_present(payload, ("cells",))
    if raw_cells is None:
        raw_cells = []
    if not isinstance(raw_cells, list):
        raise ApiError("cells 必须是数组。")
    if len(raw_cells) > MAX_CELLS:
        raise ApiError(f"cells 数量不能超过 {MAX_CELLS} 个。")
    cells = [_clean_cell(raw, index) for index, raw in enumerate(raw_cells)]

    explicit_run_status = _first_text(
        payload,
        ("run_status", "runStatus", "state"),
        "run_status",
        20,
    )
    run_status = _derive_run_status(cells, explicit_run_status)

    device_key = _first_text(
        payload,
        ("device_id", "deviceId", "device_key", "deviceKey"),
        "device_id",
        100,
    )
    if not device_key:
        pos_part = position or platform or "PCB"
        station_part = station_no or ip or "unknown"
        device_key = f"{pos_part}-{station_part}"
        device_key = re.sub(r"\s+", "-", device_key)[:100]

    testing_items = []
    seen_items = set()
    for cell in cells:
        item = cell.get("testingItem", "").strip()
        if item and item not in seen_items:
            seen_items.add(item)
            testing_items.append(item)
    current_item = " / ".join(testing_items)[:250]

    return {
        "device_key": device_key,
        "position": position,
        "cabinet_no": cabinet_no,
        "ip": ip,
        "platform": platform,
        "station_no": station_no,
        "run_status": run_status,
        "cells": cells,
        "dimm_temperature": [cell["dimmtemp"] for cell in cells],
        "chamber_temperature": [cell["chambertemp"] for cell in cells],
        "dimm_present": [cell["dimmPreset"] for cell in cells],
        "current_item": current_item,
    }


def ingest_device_status(payload, source_ip):
    data = normalize_device_status(payload, source_ip)
    now = timezone.now()
    device_key = data.pop("device_key")
    with transaction.atomic():
        device, created = TestDevice.objects.get_or_create(device_key=device_key)
        for field, value in data.items():
            setattr(device, field, value)
        device.last_seen = now
        device.save()
    return device, created


def _format_number(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _cell_label(cells, index):
    if index < len(cells) and isinstance(cells[index], dict):
        cell_no = cells[index].get("cellNo")
        if cell_no is not None and str(cell_no) != "":
            return f"Cell {cell_no}"
    return f"Cell {index}"


def _format_temperature_groups(groups, cells):
    if not isinstance(groups, list) or not groups:
        return "—"
    parts = []
    for index, group in enumerate(groups):
        if isinstance(group, list) and group:
            numbers = [_format_number(item) for item in group if item is not None]
            if numbers:
                parts.append(f"{_cell_label(cells, index)}: {' / '.join(numbers)} °C")
                continue
        parts.append(f"{_cell_label(cells, index)}: —")
    return "；".join(parts) if parts else "—"


def _is_present(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() not in {
            "",
            "0",
            "false",
            "off",
            "no",
            "none",
            "null",
            "absent",
        }
    if isinstance(value, dict):
        if "present" in value:
            return _is_present(value.get("present"))
        return bool(value)
    return bool(value)


def _format_presence_groups(groups, cells):
    if not isinstance(groups, list) or not groups:
        return "—"
    parts = []
    for index, group in enumerate(groups):
        values = group if isinstance(group, list) else []
        if not values:
            parts.append(f"{_cell_label(cells, index)}: 无数据")
            continue
        present_count = sum(1 for item in values if _is_present(item))
        total = len(values)
        if present_count == total:
            status = "在位"
        elif present_count == 0:
            status = "不在位"
        else:
            status = f"{present_count}/{total} 在位"
        parts.append(f"{_cell_label(cells, index)}: {status}")
    return "；".join(parts) if parts else "—"


RUN_STATUS_LABELS = {
    "die": "已停止",
    "idle": "空闲",
    "running": "运行中",
}


def serialize_test_device(device):
    work_order = device.work_order if device.work_order_id else None
    cells = device.cells if isinstance(device.cells, list) else []
    return {
        "id": device.id,
        "device_id": device.device_key,
        "device_key": device.device_key,
        "position": device.position,
        "cabinet_no": device.cabinet_no,
        "ip": device.ip,
        "platform": device.platform,
        "station_no": device.station_no,
        "run_status": device.run_status,
        "run_status_label": RUN_STATUS_LABELS.get(
            device.run_status, device.run_status or "未知"
        ),
        "dimm_temperature": device.dimm_temperature,
        "chamber_temperature": device.chamber_temperature,
        "dimm_present": device.dimm_present,
        "dimm_temperature_text": _format_temperature_groups(
            device.dimm_temperature, cells
        ),
        "chamber_temperature_text": _format_temperature_groups(
            device.chamber_temperature, cells
        ),
        "dimm_present_text": _format_presence_groups(
            device.dimm_present, cells
        ),
        "current_item": device.current_item,
        "cells": cells,
        "online": device.is_online,
        "status": device.status,
        "status_label": device.status_label,
        "last_seen": iso(device.last_seen),
        "process_status": device.process_status,
        "process_status_label": device.get_process_status_display(),
        "memory_confirmed": device.memory_confirmed,
        "work_order": (
            {
                "id": work_order.id,
                "code": work_order.code,
                "name": work_order.name,
                "status": work_order.status,
                "status_label": work_order.get_status_display(),
            }
            if work_order
            else None
        ),
        "created_at": iso(device.created_at),
        "updated_at": iso(device.updated_at),
    }


def serialize_result(result):
    work_order = result.work_order if result.work_order_id else None
    device = result.device if result.device_id else None
    return {
        "id": result.id,
        "work_order_id": result.work_order_id,
        "work_order_code": work_order.code if work_order else "",
        "work_order_name": work_order.name if work_order else "",
        "device_id": result.device_id,
        "device_key": device.device_key if device else "",
        "device_position": device.position if device else "",
        "device_cabinet_no": device.cabinet_no if device else "",
        "cell_no": result.cell_no,
        "dimm_no": result.dimm_no,
        "serial_number": result.serial_number,
        "status": result.status,
        "status_label": result.get_status_display(),
        "test_item": result.test_item,
        "metrics": result.metrics if isinstance(result.metrics, dict) else {},
        "message": result.message,
        "recorded_at": iso(result.recorded_at),
        "uploaded_at": iso(result.uploaded_at),
    }


def serialize_command(command):
    return {
        "id": command.id,
        "device_id": command.device_id,
        "device_key": command.device.device_key if command.device_id else "",
        "work_order_id": command.work_order_id,
        "action": command.action,
        "action_label": command.get_action_display(),
        "status": command.status,
        "status_label": command.get_status_display(),
        "payload": command.payload if isinstance(command.payload, dict) else {},
        "message": command.message,
        "created_at": iso(command.created_at),
        "delivered_at": iso(command.delivered_at),
        "acked_at": iso(command.acked_at),
    }


def serialize_workorder(work_order):
    customer = work_order.customer if work_order.customer_id else None
    creator = work_order.creator if work_order.creator_id else None
    device = (
        work_order.dispatched_device
        if work_order.dispatched_device_id
        else None
    )
    has_plan = bool(work_order.plan_file and work_order.plan_file.name)
    return {
        "id": work_order.id,
        "code": work_order.code,
        "name": work_order.name,
        "plan_file": (
            f"/api/v1/testing/workorders/{work_order.id}/plan/" if has_plan else None
        ),
        "plan_file_name": Path(work_order.plan_file.name).name if has_plan else "",
        "customer_id": work_order.customer_id,
        "customer": (
            {"id": customer.id, "code": customer.code, "name": customer.name}
            if customer
            else None
        ),
        "creator_id": work_order.creator_id,
        "creator": (
            {
                "id": creator.id,
                "username": creator.username,
                "name": creator.username,
            }
            if creator
            else None
        ),
        "created_at": iso(work_order.created_at),
        "updated_at": iso(work_order.updated_at),
        "status": work_order.status,
        "status_label": work_order.get_status_display(),
        "dispatched_device": (
            {
                "id": device.id,
                "device_key": device.device_key,
                "position": device.position,
                "cabinet_no": device.cabinet_no,
            }
            if device
            else None
        ),
        "dispatched_at": iso(work_order.dispatched_at),
        "started_at": iso(work_order.started_at),
        "finished_at": iso(work_order.finished_at),
    }


def serialize_customer(customer):
    return {
        "id": customer.id,
        "code": customer.code,
        "name": customer.name,
        "contact_person": customer.contact_person,
        "phone": customer.phone,
        "email": customer.email,
        "is_active": customer.is_active,
        "created_at": iso(customer.created_at),
        "updated_at": iso(customer.updated_at),
    }


def serialize_user(user):
    return {
        "id": user.id,
        "username": user.username,
        "name": user.username,
        "phone": user.phone,
        "email": user.email,
        "role": user.role,
        "role_label": user.get_role_display(),
        "is_active": user.is_active,
        "created_at": iso(user.created_at),
        "updated_at": iso(user.updated_at),
    }


def resolve_device(identifier):
    if identifier is None or str(identifier).strip() == "":
        raise ApiError("缺少 device_id。")
    if isinstance(identifier, bool):
        raise ApiError("device_id 无效。")
    text = str(identifier).strip()
    device = TestDevice.objects.filter(device_key=text).first()
    if device is None and text.isdigit():
        device = TestDevice.objects.filter(pk=int(text)).first()
    if device is None:
        raise ApiError("测试设备不存在。", 404)
    return device


def resolve_work_order(identifier):
    if identifier is None or str(identifier).strip() == "":
        raise ApiError("缺少 work_order_id。")
    if isinstance(identifier, bool):
        raise ApiError("work_order_id 无效。")
    text = str(identifier).strip()
    if not text.isdigit():
        raise ApiError("work_order_id 必须是整数。")
    work_order = WorkOrder.objects.filter(pk=int(text)).first()
    if work_order is None:
        raise ApiError("工单不存在。", 404)
    return work_order


def _command_payload(device, work_order):
    payload = {
        "device_id": device.device_key,
        "device_key": device.device_key,
    }
    if work_order:
        payload.update(
            {
                "work_order_id": work_order.id,
                "work_order_code": work_order.code,
                "work_order_name": work_order.name,
                "plan_file_url": (
                    f"/api/v1/testing/workorders/{work_order.id}/plan/"
                    if work_order.plan_file and work_order.plan_file.name
                    else None
                ),
            }
        )
    return payload


def perform_control(action, device_identifier, work_order_identifier=None):
    action = (action or "").strip().lower()
    valid_actions = {choice.value for choice in ControlCommand.Action}
    if action not in valid_actions:
        raise ApiError(
            "action 必须是 dispatch、confirm_memory、start 或 abort。"
        )

    with transaction.atomic():
        device = resolve_device(device_identifier)
        now = timezone.now()
        work_order = None
        message = ""

        if action == ControlCommand.Action.DISPATCH:
            work_order = resolve_work_order(work_order_identifier)
            if (
                device.work_order_id
                and device.process_status
                in {
                    TestDevice.ProcessStatus.DISPATCHED,
                    TestDevice.ProcessStatus.MEMORY_CONFIRMED,
                    TestDevice.ProcessStatus.RUNNING,
                }
            ):
                raise ApiError("该设备当前有未完成的工单，请先中止。")
            if work_order.status in {
                WorkOrder.Status.DISPATCHED,
                WorkOrder.Status.MEMORY_CONFIRMED,
                WorkOrder.Status.RUNNING,
            }:
                if (
                    work_order.dispatched_device_id
                    and work_order.dispatched_device_id != device.id
                ):
                    raise ApiError("该工单已在其他设备上执行，请先中止。")
                raise ApiError("该工单已在执行中，请先中止。")

            device.work_order = work_order
            device.process_status = TestDevice.ProcessStatus.DISPATCHED
            device.memory_confirmed = False
            device.save(
                update_fields=[
                    "work_order",
                    "process_status",
                    "memory_confirmed",
                    "updated_at",
                ]
            )
            work_order.status = WorkOrder.Status.DISPATCHED
            work_order.dispatched_device = device
            work_order.dispatched_at = now
            work_order.started_at = None
            work_order.finished_at = None
            work_order.save(
                update_fields=[
                    "status",
                    "dispatched_device",
                    "dispatched_at",
                    "started_at",
                    "finished_at",
                    "updated_at",
                ]
            )
            message = "工单已下发，等待设备确认。"

        elif action == ControlCommand.Action.CONFIRM_MEMORY:
            work_order = device.work_order if device.work_order_id else None
            if work_order is None or device.process_status in {
                TestDevice.ProcessStatus.IDLE,
                TestDevice.ProcessStatus.ABORTED,
            }:
                raise ApiError("请先下发工单，再确认上内存。")
            if device.process_status == TestDevice.ProcessStatus.RUNNING:
                raise ApiError("测试已经开始，无法再确认上内存。")
            if device.memory_confirmed:
                raise ApiError("内存已确认，无需重复操作。")

            device.memory_confirmed = True
            device.process_status = TestDevice.ProcessStatus.MEMORY_CONFIRMED
            device.save(
                update_fields=[
                    "memory_confirmed",
                    "process_status",
                    "updated_at",
                ]
            )
            work_order.status = WorkOrder.Status.MEMORY_CONFIRMED
            work_order.save(update_fields=["status", "updated_at"])
            message = "上内存已确认，可以开始测试。"

        elif action == ControlCommand.Action.START:
            work_order = device.work_order if device.work_order_id else None
            if work_order is None or device.process_status in {
                TestDevice.ProcessStatus.IDLE,
                TestDevice.ProcessStatus.ABORTED,
            }:
                raise ApiError("请先下发工单。")
            if device.process_status == TestDevice.ProcessStatus.RUNNING:
                raise ApiError("工单已在测试中。")
            if not device.memory_confirmed:
                raise ApiError("请先完成“上内存确认”。")

            device.process_status = TestDevice.ProcessStatus.RUNNING
            device.save(update_fields=["process_status", "updated_at"])
            work_order.status = WorkOrder.Status.RUNNING
            if work_order.started_at is None:
                work_order.started_at = now
            work_order.save(
                update_fields=["status", "started_at", "updated_at"]
            )
            message = "测试已开始。"

        else:  # abort
            work_order = device.work_order if device.work_order_id else None
            if work_order is None or device.process_status not in {
                TestDevice.ProcessStatus.DISPATCHED,
                TestDevice.ProcessStatus.MEMORY_CONFIRMED,
                TestDevice.ProcessStatus.RUNNING,
            }:
                raise ApiError("当前没有可中止的工单。")

            device.process_status = TestDevice.ProcessStatus.ABORTED
            device.memory_confirmed = False
            device.save(
                update_fields=[
                    "process_status",
                    "memory_confirmed",
                    "updated_at",
                ]
            )
            work_order.status = WorkOrder.Status.ABORTED
            work_order.finished_at = now
            work_order.save(update_fields=["status", "finished_at", "updated_at"])
            message = "测试已中止。"

        command = ControlCommand.objects.create(
            device=device,
            work_order=work_order,
            action=action,
            payload=_command_payload(device, work_order),
        )

    device = TestDevice.objects.select_related("work_order").get(pk=device.pk)
    if work_order is not None:
        work_order.refresh_from_db()
    return message, device, work_order, command


RESULT_STATUS_MAP = {
    "pass": TestResult.ResultStatus.PASS,
    "passed": TestResult.ResultStatus.PASS,
    "ok": TestResult.ResultStatus.PASS,
    "success": TestResult.ResultStatus.PASS,
    "succeed": TestResult.ResultStatus.PASS,
    "通过": TestResult.ResultStatus.PASS,
    "成功": TestResult.ResultStatus.PASS,
    "合格": TestResult.ResultStatus.PASS,
    "fail": TestResult.ResultStatus.FAIL,
    "failed": TestResult.ResultStatus.FAIL,
    "failure": TestResult.ResultStatus.FAIL,
    "ng": TestResult.ResultStatus.FAIL,
    "失败": TestResult.ResultStatus.FAIL,
    "不通过": TestResult.ResultStatus.FAIL,
    "不合格": TestResult.ResultStatus.FAIL,
    "error": TestResult.ResultStatus.ERROR,
    "err": TestResult.ResultStatus.ERROR,
    "exception": TestResult.ResultStatus.ERROR,
    "异常": TestResult.ResultStatus.ERROR,
    "错误": TestResult.ResultStatus.ERROR,
    "skipped": TestResult.ResultStatus.SKIPPED,
    "skip": TestResult.ResultStatus.SKIPPED,
    "跳过": TestResult.ResultStatus.SKIPPED,
    "忽略": TestResult.ResultStatus.SKIPPED,
    "na": TestResult.ResultStatus.SKIPPED,
    "n/a": TestResult.ResultStatus.SKIPPED,
    "running": TestResult.ResultStatus.RUNNING,
    "run": TestResult.ResultStatus.RUNNING,
    "testing": TestResult.ResultStatus.RUNNING,
    "test": TestResult.ResultStatus.RUNNING,
    "测试中": TestResult.ResultStatus.RUNNING,
    "运行中": TestResult.ResultStatus.RUNNING,
}


def _normalize_result_status(value):
    if value is None or str(value).strip() == "":
        return TestResult.ResultStatus.RUNNING
    text = str(value).strip().lower()
    if text not in RESULT_STATUS_MAP:
        raise ApiError(
            f"未知的测试结果状态：{value}（支持 pass/fail/error/skipped/running）。"
        )
    return RESULT_STATUS_MAP[text]


def _parse_result_time(raw):
    if raw is None or raw == "":
        return timezone.now()
    if not isinstance(raw, str):
        raise ApiError("recorded_at 必须是 ISO 8601 格式的字符串。")
    parsed = parse_datetime(raw.strip())
    if parsed is None:
        raise ApiError(
            "recorded_at 格式无效，请使用 ISO 8601，例如 2026-12-28T10:30:00+08:00。"
        )
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_default_timezone())
    return parsed


def _clean_result_metrics(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ApiError("metrics 必须是 JSON 对象。")
    try:
        encoded = json.dumps(
            raw, ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ApiError("metrics 不是有效的 JSON 数据。") from exc
    if len(encoded) > MAX_RESULT_METRICS_BYTES:
        raise ApiError("metrics 数据不能超过 32 KB。")
    return raw


def _clean_result_item(raw, index):
    if not isinstance(raw, dict):
        raise ApiError(f"results[{index}] 必须是 JSON 对象。")

    cell_no = _text_value(
        _first_present(raw, ("cell_no", "cellNo", "cell")),
        f"results[{index}].cell_no",
        30,
    )
    dimm_no = _text_value(
        _first_present(
            raw, ("dimm_no", "dimmNo", "dimm", "slot", "dimm_slot")
        ),
        f"results[{index}].dimm_no",
        50,
    )
    serial_number = _text_value(
        _first_present(
            raw, ("serial_number", "serialNumber", "serial", "sn", "dimm_sn")
        ),
        f"results[{index}].serial_number",
        100,
    )
    if not dimm_no and not serial_number:
        raise ApiError(
            f"results[{index}] 必须包含 dimm_no（内存条编号）或 serial_number（序列号）。"
        )

    status = _normalize_result_status(
        _first_present(raw, ("status", "result"))
    )
    test_item = _text_value(
        _first_present(raw, ("test_item", "testingItem", "item")),
        f"results[{index}].test_item",
        200,
    )
    message = _text_value(
        _first_present(raw, ("message", "remark", "note", "comment")),
        f"results[{index}].message",
        2000,
    )
    metrics = _clean_result_metrics(
        _first_present(raw, ("metrics", "detail", "details", "extra"))
    )
    recorded_at = _parse_result_time(
        _first_present(
            raw, ("recorded_at", "recordedAt", "timestamp", "time")
        )
    )
    return {
        "cell_no": cell_no,
        "dimm_no": dimm_no,
        "serial_number": serial_number,
        "status": status,
        "test_item": test_item,
        "message": message,
        "metrics": metrics,
        "recorded_at": recorded_at,
    }


def ingest_results(payload, source_ip):
    if not isinstance(payload, dict):
        raise ApiError("请求体必须是 JSON 对象。")

    work_order_identifier = _first_present(
        payload, ("work_order_id", "workOrderId", "work_order")
    )
    work_order = resolve_work_order(work_order_identifier)

    raw_results = _first_present(payload, ("results",))
    if raw_results is None:
        if any(
            key in payload
            for key in (
                "dimm_no",
                "dimmNo",
                "serial_number",
                "serial",
                "status",
                "result",
            )
        ):
            raw_results = [payload]
        else:
            raise ApiError("缺少 results 数组，或单条测试结果字段。")
    if isinstance(raw_results, dict):
        raw_results = [raw_results]
    if not isinstance(raw_results, list):
        raise ApiError("results 必须是数组。")
    if not raw_results:
        raise ApiError("results 不能为空。")
    if len(raw_results) > MAX_RESULTS_PER_UPLOAD:
        raise ApiError(
            f"单次上传的测试结果不能超过 {MAX_RESULTS_PER_UPLOAD} 条。"
        )

    device = None
    device_identifier = _first_present(
        payload, ("device_id", "deviceId", "device_key", "deviceKey")
    )
    if device_identifier is not None and str(device_identifier).strip():
        device_text = str(device_identifier).strip()
        if len(device_text) > 100:
            raise ApiError("device_id 不能超过 100 个字符。")
        device = TestDevice.objects.filter(device_key=device_text).first()
        if device is None and device_text.isdigit():
            device = TestDevice.objects.filter(pk=int(device_text)).first()

    cleaned_items = [
        _clean_result_item(raw, index)
        for index, raw in enumerate(raw_results)
    ]

    with transaction.atomic():
        if device is None and device_identifier is not None and str(device_identifier).strip():
            device = TestDevice.objects.create(
                device_key=str(device_identifier).strip(),
                ip=source_ip or "",
            )
        created = [
            TestResult.objects.create(
                work_order=work_order,
                device=device,
                **item,
            )
            for item in cleaned_items
        ]

    return work_order, created


def serialize_overview():
    from apps.accounts.models import User
    from apps.customers.models import Customer

    work_orders = list(
        WorkOrder.objects.select_related(
            "customer", "creator", "dispatched_device"
        ).all()
    )
    devices = list(
        TestDevice.objects.select_related("work_order").all()
    )
    results = list(
        TestResult.objects.select_related(
            "work_order", "device"
        ).order_by("-recorded_at", "-id")[:100]
    )
    customers = list(Customer.objects.all())
    users = list(User.objects.all().order_by("id"))
    commands = list(
        ControlCommand.objects.select_related("device", "work_order").all()[:20]
    )
    total_results = TestResult.objects.count()
    passed_results = TestResult.objects.filter(
        status=TestResult.ResultStatus.PASS
    ).count()
    failed_results = TestResult.objects.filter(
        status=TestResult.ResultStatus.FAIL
    ).count()
    online_devices = sum(1 for device in devices if device.is_online)

    return {
        "workorders": [serialize_workorder(item) for item in work_orders],
        "devices": [serialize_test_device(item) for item in devices],
        "results": [serialize_result(item) for item in results],
        "customers": [serialize_customer(item) for item in customers],
        "users": [serialize_user(item) for item in users],
        "commands": [serialize_command(item) for item in commands],
        "summary": {
            "workorders": len(work_orders),
            "devices": len(devices),
            "devices_online": online_devices,
            "devices_offline": len(devices) - online_devices,
            "results": total_results,
            "results_passed": passed_results,
            "results_failed": failed_results,
        },
        "server_time": iso(timezone.now()),
        "offline_after_seconds": getattr(
            settings, "PCB_DEVICE_OFFLINE_SECONDS", 15
        ),
    }
