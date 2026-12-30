import logging
from time import monotonic


request_logger = logging.getLogger("api.requests")


class RequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started_at = monotonic()
        status_code = 500
        try:
            response = self.get_response(request)
            status_code = response.status_code
            return response
        finally:
            user = getattr(request, "user", None)
            request_logger.info(
                "http_request",
                extra={
                    "event_data": {
                        "method": request.method,
                        "path": request.path,
                        "status": status_code,
                        "duration_ms": round((monotonic() - started_at) * 1000, 2),
                        "user_id": (
                            user.pk
                            if user is not None and getattr(user, "is_authenticated", False)
                            else None
                        ),
                    }
                },
            )
