from __future__ import annotations

import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from python_shared.contract import (
    Conflict,
    Forbidden,
    create_item,
    database_ready,
    enqueue_rebuild,
    get_item,
    principal_from_authorization,
    validate_item_payload,
)


def health(_request):
    try:
        ready = database_ready()
    except Exception:
        ready = False
    if not ready:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


def _principal(request):
    return principal_from_authorization(request.headers.get("Authorization"))


@csrf_exempt
def items(request):
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    principal = _principal(request)
    if principal is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        payload = json.loads(request.body.decode("utf-8"))
        item_payload = validate_item_payload(payload)
        item = create_item(
            principal,
            request.headers.get("Idempotency-Key"),
            item_payload["title"],
            item_payload["description"],
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "invalid_request"}, status=400)
    except Forbidden:
        return JsonResponse({"error": "forbidden"}, status=403)
    except Conflict:
        return JsonResponse({"error": "idempotency_conflict"}, status=409)
    return JsonResponse(item, status=201)


def item_detail(request, item_id: str):
    if request.method != "GET":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    principal = _principal(request)
    if principal is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    item = get_item(principal, item_id)
    if item is None:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse(item)


@csrf_exempt
def rebuild(request, item_id: str):
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    principal = _principal(request)
    if principal is None:
        return JsonResponse({"error": "unauthorized"}, status=401)
    try:
        job_id = enqueue_rebuild(principal, item_id, request.headers.get("Idempotency-Key"))
    except ValueError:
        return JsonResponse({"error": "invalid_request"}, status=400)
    except Forbidden:
        return JsonResponse({"error": "forbidden"}, status=403)
    except Conflict:
        return JsonResponse({"error": "idempotency_conflict"}, status=409)
    if job_id is None:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({"job_id": job_id, "status": "queued"}, status=202)
