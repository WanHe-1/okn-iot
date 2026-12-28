import hmac
import ipaddress
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import FileResponse
from django.shortcuts import render
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.customers.models import Customer
from apps.workorders.models import WorkOrder, validate_plan_file

from . import services
from .models import ControlCommand, TestDevice, TestResult
from .services import ApiError


def _error(message, status_code=status.HTTP_400_BAD_REQUEST):
    return Response({"detail": message}, status=status_code)


def _handle_api_error(exc):
    if isinstance(exc, ApiError):
        return _error(exc.message, exc.status_code)
    raise exc


def _extract_source_ip(request):
    remote = request.META.get("REMOTE_ADDR", "")
    try:
        return str(ipaddress.ip_address(remote))
    except ValueError:
        return ""


def _extract_token(request):
    token = (request.headers.get("X-Ingest-Token") or "").strip()
    if token:
        return token
    authorization = request.headers.get("Authorization", "")
    if authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return ""


def _token_error_response(request):
    expected = (getattr(settings, "PCB_INGEST_TOKEN", "") or "").strip()
    if not expected:
        return _error(
            "服务端未配置采集令牌，已拒绝上报。",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    provided = _extract_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        return _error("无效的采集令牌。", status.HTTP_401_UNAUTHORIZED)
    return None


def _dict_payload(request):
    payload = request.data
    if not isinstance(payload, dict):
        raise ApiError("请求体必须是 JSON 对象。")
    return payload


class PublicAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]


class DeviceStatusIngestView(PublicAPIView):
    def post(self, request):
        token_error = _token_error_response(request)
        if token_error:
            return token_error
        try:
            payload = _dict_payload(request)
            device, created = services.ingest_device_status(
                payload, _extract_source_ip(request) or None
            )
        except ApiError as exc:
            return _handle_api_error(exc)

        device = TestDevice.objects.select_related("work_order").get(pk=device.pk)
        return Response(
            {
                "ok": True,
                "created": created,
                "device": services.serialize_test_device(device),
                "server_time": services.iso(timezone.now()),
            }
        )


class DeviceControlPollView(PublicAPIView):
    def get(self, request, device_key):
        token_error = _token_error_response(request)
        if token_error:
            return token_error
        try:
            device = services.resolve_device(device_key)
        except ApiError as exc:
            return _handle_api_error(exc)

        now = timezone.now()
        commands = list(
            device.commands.filter(status=ControlCommand.Status.PENDING)
            .select_related("device", "work_order")
            .order_by("created_at", "id")
        )
        undelivered_ids = [item.id for item in commands if item.delivered_at is None]
        if undelivered_ids:
            device.commands.filter(id__in=undelivered_ids).update(delivered_at=now)
            for item in commands:
                if item.id in undelivered_ids:
                    item.delivered_at = now

        device = TestDevice.objects.select_related("work_order").get(pk=device.pk)
        return Response(
            {
                "ok": True,
                "device": services.serialize_test_device(device),
                "commands": [services.serialize_command(item) for item in commands],
                "server_time": services.iso(now),
            }
        )


class DeviceControlAckView(PublicAPIView):
    def post(self, request, device_key):
        token_error = _token_error_response(request)
        if token_error:
            return token_error
        try:
            device = services.resolve_device(device_key)
            payload = _dict_payload(request)
            raw_id = payload.get("command_id")
            if raw_id is None or str(raw_id).strip() == "":
                raise ApiError("缺少 command_id。")
            if isinstance(raw_id, bool) or not str(raw_id).strip().isdigit():
                raise ApiError("command_id 必须是整数。")
            raw_status = str(payload.get("status", "acked")).strip().lower()
            if raw_status not in {
                ControlCommand.Status.ACKED,
                ControlCommand.Status.FAILED,
            }:
                raise ApiError("status 必须是 acked 或 failed。")
            message = payload.get("message") or ""
            if not isinstance(message, str):
                raise ApiError("message 必须是字符串。")
            message = message.strip()[:2000]
        except ApiError as exc:
            return _handle_api_error(exc)

        command = ControlCommand.objects.filter(
            pk=int(str(raw_id).strip()), device=device
        ).first()
        if command is None:
            return _error("控制指令不存在。", status.HTTP_404_NOT_FOUND)
        command.status = raw_status
        command.message = message
        command.acked_at = timezone.now()
        if command.delivered_at is None:
            command.delivered_at = command.acked_at
        command.save(
            update_fields=["status", "message", "acked_at", "delivered_at"]
        )
        return Response(
            {
                "ok": True,
                "command": services.serialize_command(command),
            }
        )


class ResultIngestView(PublicAPIView):
    def post(self, request):
        token_error = _token_error_response(request)
        if token_error:
            return token_error
        try:
            payload = _dict_payload(request)
            work_order, created = services.ingest_results(
                payload, _extract_source_ip(request) or None
            )
        except ApiError as exc:
            return _handle_api_error(exc)

        return Response(
            {
                "ok": True,
                "work_order_id": work_order.id,
                "count": len(created),
                "created": [services.serialize_result(item) for item in created],
                "server_time": services.iso(timezone.now()),
            },
            status=status.HTTP_201_CREATED,
        )


class ResultListView(PublicAPIView):
    def post(self, request):
        token_error = _token_error_response(request)
        if token_error:
            return token_error
        try:
            payload = _dict_payload(request)
            work_order, created = services.ingest_results(
                payload, _extract_source_ip(request) or None
            )
        except ApiError as exc:
            return _handle_api_error(exc)

        return Response(
            {
                "ok": True,
                "work_order_id": work_order.id,
                "count": len(created),
                "created": [services.serialize_result(item) for item in created],
                "server_time": services.iso(timezone.now()),
            },
            status=status.HTTP_201_CREATED,
        )

    def get(self, request):
        queryset = TestResult.objects.select_related(
            "work_order", "device"
        ).order_by("-recorded_at", "-id")
        work_order_id = request.query_params.get("work_order_id")
        if work_order_id not in (None, ""):
            if not str(work_order_id).strip().isdigit():
                return _error("work_order_id 必须是整数。")
            queryset = queryset.filter(work_order_id=int(work_order_id))
        device_identifier = request.query_params.get("device_id")
        if device_identifier not in (None, ""):
            try:
                device = services.resolve_device(device_identifier)
            except ApiError as exc:
                return _handle_api_error(exc)
            queryset = queryset.filter(device=device)

        limit = 100
        raw_limit = request.query_params.get("limit")
        if raw_limit not in (None, ""):
            if not str(raw_limit).strip().isdigit():
                return _error("limit 必须是整数。")
            limit = max(1, min(int(raw_limit), 500))
        total = queryset.count()
        results = list(queryset[:limit])
        return Response(
            {
                "results": [services.serialize_result(item) for item in results],
                "total": total,
                "limit": limit,
                "server_time": services.iso(timezone.now()),
            }
        )


class OverviewView(PublicAPIView):
    def get(self, request):
        return Response(services.serialize_overview())


class ControlActionView(PublicAPIView):
    def post(self, request):
        try:
            payload = _dict_payload(request)
            action = payload.get("action")
            if not isinstance(action, str):
                raise ApiError("缺少 action。")
            device_identifier = (
                payload.get("device_id")
                if payload.get("device_id") is not None
                else payload.get("device")
            )
            work_order_identifier = (
                payload.get("work_order_id")
                if payload.get("work_order_id") is not None
                else payload.get("work_order")
            )
            message, device, work_order, command = services.perform_control(
                action, device_identifier, work_order_identifier
            )
        except ApiError as exc:
            return _handle_api_error(exc)

        return Response(
            {
                "ok": True,
                "message": message,
                "device": services.serialize_test_device(device),
                "work_order": (
                    services.serialize_workorder(work_order)
                    if work_order is not None
                    else None
                ),
                "command": services.serialize_command(command),
            }
        )


def _clean_required_text(payload, keys, field, max_length):
    raw = None
    for key in keys:
        if key in payload:
            raw = payload.get(key)
            break
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(f"{field} 不能为空。")
    value = raw.strip()
    if len(value) > max_length:
        raise ApiError(f"{field} 不能超过 {max_length} 个字符。")
    return value


def _clean_optional_text(payload, field, max_length, default=None):
    if field not in payload:
        return default
    raw = payload.get(field)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ApiError(f"{field} 必须是字符串。")
    value = raw.strip()
    if len(value) > max_length:
        raise ApiError(f"{field} 不能超过 {max_length} 个字符。")
    return value


def _clean_email(value):
    if not value:
        return ""
    try:
        validate_email(value)
    except ValidationError as exc:
        raise ApiError("邮箱格式不正确。") from exc
    return value


class CustomerListCreateView(PublicAPIView):
    def get(self, request):
        customers = Customer.objects.all()
        return Response(
            {
                "customers": [services.serialize_customer(item) for item in customers],
                "total": customers.count(),
            }
        )

    def post(self, request):
        try:
            payload = _dict_payload(request)
            name = _clean_required_text(payload, ("name",), "客户名称", 150)
            code = _clean_optional_text(payload, "code", 50, default="")
            if code and Customer.objects.filter(code=code).exists():
                raise ApiError("客户编号已存在。")
            email = _clean_email(
                _clean_optional_text(payload, "email", 254, default="")
            )
            customer = Customer.objects.create(
                name=name,
                code=code,
                contact_person=_clean_optional_text(
                    payload, "contact_person", 100, default=""
                ),
                phone=_clean_optional_text(payload, "phone", 30, default=""),
                email=email,
                address=_clean_optional_text(payload, "address", 2000, default=""),
                description=_clean_optional_text(
                    payload, "description", 2000, default=""
                ),
                is_active=bool(payload.get("is_active", True)),
            )
        except ApiError as exc:
            return _handle_api_error(exc)
        return Response(
            services.serialize_customer(customer),
            status=status.HTTP_201_CREATED,
        )


class UserListCreateView(PublicAPIView):
    def get(self, request):
        users = User.objects.all().order_by("id")
        return Response(
            {
                "users": [services.serialize_user(item) for item in users],
                "total": users.count(),
            }
        )

    def post(self, request):
        try:
            payload = _dict_payload(request)
            username = _clean_required_text(
                payload, ("username", "name"), "用户名称", 150
            )
            if User.objects.filter(username=username).exists():
                raise ApiError("用户名称已存在。")
            raw_password = payload.get("password")
            if not isinstance(raw_password, str) or not raw_password:
                raise ApiError("密码不能为空。")
            if len(raw_password) > 128:
                raise ApiError("密码不能超过 128 个字符。")
            role = str(payload.get("role") or User.Role.TESTER).strip()
            if role not in User.Role.values:
                raise ApiError("权限必须是 admin 或 tester。")
            phone = _clean_optional_text(payload, "phone", 20, default="")
            email = _clean_email(
                _clean_optional_text(payload, "email", 254, default="")
            )
            user = User(
                username=username,
                phone=phone,
                email=email,
                role=role,
                is_staff=role == User.Role.ADMIN,
            )
            user.set_password(raw_password)
            user.save()
        except ApiError as exc:
            return _handle_api_error(exc)
        return Response(
            services.serialize_user(user),
            status=status.HTTP_201_CREATED,
        )


class UserDetailView(PublicAPIView):
    def patch(self, request, pk):
        user = User.objects.filter(pk=pk).first()
        if user is None:
            return _error("用户不存在。", status.HTTP_404_NOT_FOUND)
        try:
            payload = _dict_payload(request)
            if "username" in payload or "name" in payload:
                username = _clean_required_text(
                    payload, ("username", "name"), "用户名称", 150
                )
                if User.objects.filter(username=username).exclude(pk=user.pk).exists():
                    raise ApiError("用户名称已存在。")
                user.username = username
            if "password" in payload:
                raw_password = payload.get("password")
                if not isinstance(raw_password, str) or not raw_password:
                    raise ApiError("密码不能为空。")
                if len(raw_password) > 128:
                    raise ApiError("密码不能超过 128 个字符。")
                user.set_password(raw_password)
            if "phone" in payload:
                user.phone = _clean_optional_text(
                    payload, "phone", 20, default=""
                )
            if "email" in payload:
                user.email = _clean_email(
                    _clean_optional_text(payload, "email", 254, default="")
                )
            if "role" in payload:
                role = str(payload.get("role") or "").strip()
                if role not in User.Role.values:
                    raise ApiError("权限必须是 admin 或 tester。")
                user.role = role
                user.is_staff = role == User.Role.ADMIN
            if "is_active" in payload:
                user.is_active = bool(payload.get("is_active"))
            user.save()
        except ApiError as exc:
            return _handle_api_error(exc)
        return Response(services.serialize_user(user))


class WorkOrderListCreateView(PublicAPIView):
    def get(self, request):
        work_orders = WorkOrder.objects.select_related(
            "customer", "creator", "dispatched_device"
        ).all()
        return Response(
            {
                "workorders": [
                    services.serialize_workorder(item) for item in work_orders
                ],
                "total": work_orders.count(),
            }
        )

    def post(self, request):
        payload = request.data
        if not isinstance(payload, dict) and hasattr(payload, "dict"):
            payload = payload.dict()
        try:
            if not isinstance(payload, dict):
                raise ApiError("请求体必须是表单或 JSON 对象。")
            name = _clean_required_text(payload, ("name",), "工单名称", 150)
            customer_identifier = payload.get("customer_id")
            if customer_identifier in (None, ""):
                customer_identifier = payload.get("customer")
            if customer_identifier in (None, ""):
                raise ApiError("请选择所属客户（customer_id）。")
            if isinstance(customer_identifier, bool) or not str(
                customer_identifier
            ).strip().isdigit():
                raise ApiError("customer_id 必须是整数。")
            customer = Customer.objects.filter(
                pk=int(str(customer_identifier).strip())
            ).first()
            if customer is None:
                raise ApiError("客户不存在。", status.HTTP_404_NOT_FOUND)

            creator_identifier = payload.get("creator_id")
            if creator_identifier in (None, ""):
                creator_identifier = payload.get("creator")
            creator = None
            if creator_identifier not in (None, ""):
                if isinstance(creator_identifier, bool) or not str(
                    creator_identifier
                ).strip().isdigit():
                    raise ApiError("creator_id 必须是整数。")
                creator = User.objects.filter(
                    pk=int(str(creator_identifier).strip())
                ).first()
                if creator is None:
                    raise ApiError("创建人不存在。", status.HTTP_404_NOT_FOUND)
            else:
                if getattr(request, "user", None) and request.user.is_authenticated:
                    creator = request.user
                else:
                    creator = (
                        User.objects.filter(is_superuser=True)
                        .order_by("id")
                        .first()
                        or User.objects.order_by("id").first()
                    )
                if creator is None:
                    raise ApiError("缺少创建人，请先创建用户或指定 creator_id。")

            code = _clean_optional_text(payload, "code", 50, default="")
            if code and WorkOrder.objects.filter(code=code).exists():
                raise ApiError("工单编号已存在。")

            plan_file = request.FILES.get("plan_file")
            if plan_file is not None:
                try:
                    validate_plan_file(plan_file)
                except ValidationError as exc:
                    raise ApiError("；".join(exc.messages)) from exc

            work_order = WorkOrder.objects.create(
                code=code,
                name=name,
                plan_file=plan_file,
                customer=customer,
                creator=creator,
            )
        except ApiError as exc:
            return _handle_api_error(exc)

        work_order = WorkOrder.objects.select_related(
            "customer", "creator", "dispatched_device"
        ).get(pk=work_order.pk)
        return Response(
            services.serialize_workorder(work_order),
            status=status.HTTP_201_CREATED,
        )


class WorkOrderPlanView(PublicAPIView):
    def get(self, request, pk):
        work_order = WorkOrder.objects.filter(pk=pk).first()
        if (
            work_order is None
            or not work_order.plan_file
            or not work_order.plan_file.name
        ):
            return _error("测试计划文件不存在。", status.HTTP_404_NOT_FOUND)
        try:
            path = Path(work_order.plan_file.path)
        except (ValueError, NotImplementedError):
            return _error("测试计划文件不可读取。", status.HTTP_404_NOT_FOUND)
        if not path.is_file():
            return _error("测试计划文件不存在。", status.HTTP_404_NOT_FOUND)
        return FileResponse(
            open(path, "rb"),
            as_attachment=True,
            filename=path.name,
        )


def testing_page(request):
    return render(request, "telemetry/testing.html")
