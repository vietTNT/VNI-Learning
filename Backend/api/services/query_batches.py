def queryset_batches(queryset, *, batch_size):
    """Yield materialized PK pages without an open streaming DB cursor.

    MySQLdb cannot safely execute writes on a connection while Django's
    ``QuerySet.iterator()`` still owns an unbuffered result set. Keyset pages
    close each SELECT before callers process and potentially write the batch.
    """
    if batch_size < 1:
        raise ValueError('batch_size must be at least 1')

    last_pk = None
    while True:
        page = queryset.order_by('pk')
        if last_pk is not None:
            page = page.filter(pk__gt=last_pk)
        batch = list(page[:batch_size])
        if not batch:
            return
        yield batch
        last_pk = batch[-1].pk
