from rest_framework.pagination import PageNumberPagination


class BoundedPageNumberPagination(PageNumberPagination):
    """Allow small client-selected pages without permitting unbounded list reads."""

    page_size_query_param = 'page_size'
    max_page_size = 24
