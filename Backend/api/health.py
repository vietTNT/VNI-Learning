import logging

from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET


logger = logging.getLogger('api.requests')


@require_GET
def liveness(request):
    """Report whether the web process can serve requests."""
    return JsonResponse({'status': 'ok'})


@require_GET
def readiness(request):
    """Report whether the relational system of record is reachable."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except DatabaseError as exc:
        cause = exc.__cause__
        logger.error(
            'database_readiness_failed',
            extra={'event_data': {
                'error_type': type(exc).__name__,
                'cause_type': type(cause).__name__ if cause else None,
                'sqlstate': getattr(cause, 'sqlstate', None),
            }},
        )
        return JsonResponse({'status': 'unavailable'}, status=503)
    return JsonResponse({'status': 'ready'})
