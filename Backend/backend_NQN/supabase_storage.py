"""Django storage settings for a private Supabase bucket via its S3 endpoint."""

import os
from urllib.parse import urlsplit

from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from django.core.exceptions import ImproperlyConfigured


def _required(name):
    value = os.getenv(name, '').strip()
    if not value:
        raise ImproperlyConfigured(f'{name} is required for Supabase Storage')
    return value


def storage_config(location):
    endpoint = _required('SUPABASE_S3_ENDPOINT').rstrip('/')
    url = urlsplit(endpoint)
    if (
        url.scheme != 'https' or not url.hostname or url.username is not None
        or url.path != '/storage/v1/s3' or url.query or url.fragment
    ):
        raise ImproperlyConfigured('Use the HTTPS SUPABASE_S3_ENDPOINT from Storage settings')
    return {
        'BACKEND': 'storages.backends.s3.S3Storage',
        'OPTIONS': {
            'bucket_name': _required('SUPABASE_STORAGE_BUCKET'),
            'access_key': _required('SUPABASE_S3_ACCESS_KEY_ID'),
            'secret_key': _required('SUPABASE_S3_SECRET_ACCESS_KEY'),
            'region_name': _required('SUPABASE_S3_REGION'),
            'endpoint_url': endpoint,
            'location': location,
            'file_overwrite': False,
            'default_acl': None,
            'querystring_auth': True,
            'querystring_expire': 3600,
            'max_memory_size': 2 * 1024 * 1024,
            'transfer_config': TransferConfig(use_threads=False),
            'client_config': Config(
                signature_version='s3v4',
                s3={'addressing_style': 'path'},
                request_checksum_calculation='when_required',
                response_checksum_validation='when_required',
                connect_timeout=5,
                read_timeout=30,
                retries={'max_attempts': 2},
            ),
        },
    }
